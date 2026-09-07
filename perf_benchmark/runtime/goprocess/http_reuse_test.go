package goprocess

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

type completionDecoder struct{ finished chan struct{} }

func (*completionDecoder) Feed(data []byte, stream bool) (int64, bool, error) {
	if string(data) == "[DONE]" {
		return 0, true, nil
	}
	return 1, false, nil
}
func (d *completionDecoder) Finish(string) (Content, error) {
	if d.finished != nil {
		close(d.finished)
	}
	return Content{Valid: true, Chars: 1}, nil
}

func TestProtocolCompletionPreservesHTTPConnectionReuse(t *testing.T) {
	var connections atomic.Int64
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = io.WriteString(w, "data: piece\n\ndata: [DONE]\n\n")
		_ = http.NewResponseController(w).Flush()
		// Protocol completion and the HTTP message boundary may arrive separately.
		time.Sleep(20 * time.Millisecond)
	}))
	server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
		if state == http.StateNew {
			connections.Add(1)
		}
	}
	server.Start()
	defer server.Close()
	client := NewHTTP()
	defer client.Close()
	for i := 0; i < 2; i++ {
		result := client.Execute(context.Background(), Command{ConnectionScope: "trial", Method: "POST", URL: server.URL, Stream: true, Timeout: 1}, nil, &completionDecoder{})
		if result.Status != "succeeded" || len(result.Samples) != 1 {
			t.Fatalf("unexpected request result: %+v", result)
		}
		if *result.CompletedNS != result.Samples[0][1] {
			t.Fatal("HTTP cleanup changed response timing")
		}
	}
	if connections.Load() != 1 {
		t.Fatalf("two completed streams used %d connections, want 1", connections.Load())
	}
}

func TestHTTPDrainIsBoundedWithoutRewritingCompletedFacts(t *testing.T) {
	for _, mode := range []string{"deadline", "parent-cancel", "cleanup-budget"} {
		t.Run(mode, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_, _ = io.Copy(io.Discard, r.Body)
				_, _ = io.WriteString(w, "data: piece\n\ndata: [DONE]\n\n")
				_ = http.NewResponseController(w).Flush()
				<-r.Context().Done()
			}))
			defer server.Close()
			client := NewHTTP()
			defer client.Close()
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			finished := make(chan struct{})
			results := make(chan Outcome, 1)
			timeout := .05
			if mode != "deadline" {
				timeout = 5
			}
			go func() {
				results <- client.Execute(ctx, Command{ConnectionScope: "trial", Method: "POST", URL: server.URL, Stream: true, Timeout: timeout}, nil, &completionDecoder{finished: finished})
			}()
			select {
			case <-finished:
			case <-time.After(time.Second):
				t.Fatal("protocol result did not settle")
			}
			if mode == "parent-cancel" {
				cancel()
			}
			select {
			case result := <-results:
				if result.Status != "succeeded" || result.Origin != "" || len(result.Samples) != 1 {
					t.Fatalf("cleanup rewrote result: %+v", result)
				}
				if *result.CompletedNS != result.Samples[0][1] {
					t.Fatal("cleanup changed raw completion timestamp")
				}
			case <-time.After(time.Second):
				t.Fatal("HTTP drain ignored cancellation/deadline")
			}
		})
	}
}

func TestConnectionScopesOverHTTPAndHTTPS(t *testing.T) {
	for _, secure := range []bool{false, true} {
		for _, scope := range []string{"session", "request", "trial"} {
			t.Run(fmt.Sprintf("tls=%v/%s", secure, scope), func(t *testing.T) {
				var connections atomic.Int64
				server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					_, _ = io.Copy(io.Discard, r.Body)
					_, _ = io.WriteString(w, "data: piece\n\ndata: [DONE]\n\n")
				}))
				server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
					if state == http.StateNew {
						connections.Add(1)
					}
				}
				if secure {
					server.EnableHTTP2 = true
					server.StartTLS()
				} else {
					server.Start()
				}
				defer server.Close()
				client := NewHTTP()
				defer client.Close()
				for _, id := range []string{"one", "two"} {
					for i := 0; i < 2; i++ {
						result := client.Execute(context.Background(), Command{
							ConnectionScope: scope, SessionID: id,
							Method: "POST", URL: server.URL, Stream: true, Timeout: 2,
						}, nil, &completionDecoder{})
						if result.Status != "succeeded" {
							t.Fatalf("request failed: %+v", result)
						}
					}
					if scope == "session" {
						client.CloseSession(id)
					}
				}
				expected := map[string]int64{"session": 2, "request": 4, "trial": 1}[scope]
				if connections.Load() != expected {
					t.Fatalf("connections=%d, want %d", connections.Load(), expected)
				}
				if scope == "session" && len(client.clients) != 0 {
					t.Fatal("closed sessions retain clients")
				}
			})
		}
	}
}

func TestHTTPSCertificateVerificationCanBeEnabled(t *testing.T) {
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {}))
	defer server.Close()
	client := NewHTTP()
	defer client.Close()
	result := client.Execute(context.Background(), Command{
		ConnectionScope: "trial", VerifySSL: true,
		Method: "POST", URL: server.URL, Timeout: 2,
	}, nil, &completionDecoder{})
	if result.Status != "failed" || result.Origin != "transport" {
		t.Fatalf("untrusted certificate accepted: %+v", result)
	}
}
