package goprocess

import (
	"context"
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
		result := client.Execute(context.Background(), Command{Method: "POST", URL: server.URL, Stream: true, Timeout: 1}, nil, &completionDecoder{})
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
				results <- client.Execute(ctx, Command{Method: "POST", URL: server.URL, Stream: true, Timeout: timeout}, nil, &completionDecoder{finished: finished})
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
