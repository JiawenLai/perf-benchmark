package goadapter

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestExecuteStreamsNormalizedEvents(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = io.WriteString(w, "data: {\"choices\":[{\"delta\":{\"content\":\"hello\"}}]}\n\n")
		_, _ = io.WriteString(w, "data: [DONE]\n\n")
	}))
	defer server.Close()
	a := New(2)
	var events []Event
	err := a.Execute(context.Background(), Command{Kind: "execute", RunID: "run", TrialID: "trial", AttemptID: "attempt", Payload: map[string]any{"url": server.URL, "body": map[string]any{"x": 1}}}, func(event Event) error { events = append(events, event); return nil })
	if err != nil { t.Fatal(err) }
	if len(events) != 3 || events[0].Kind != "started" || events[1].Kind != "delta" || events[2].Kind != "completed" { t.Fatalf("unexpected events: %#v", events) }
	if events[2].Payload["ttft_ns"] == nil { t.Fatal("missing TTFT") }
}

func TestCancelStopsInFlightRequest(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() }))
	defer server.Close()
	a := New(1); ctx, cancel := context.WithCancel(context.Background()); defer cancel()
	done := make(chan error, 1); started := make(chan struct{})
	go func() { done <- a.Execute(ctx, Command{RunID: "run", AttemptID: "attempt", Payload: map[string]any{"url": server.URL, "body": json.RawMessage(`{}`)}}, func(event Event) error { if event.Kind == "started" { close(started) }; return nil }) }()
	<-started; a.Cancel("run", "attempt")
	if err := <-done; err == nil || !strings.Contains(err.Error(), "context canceled") { t.Fatalf("expected cancellation, got %v", err) }
}
