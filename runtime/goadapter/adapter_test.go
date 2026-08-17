package goadapter

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestExecutePreservesMultimodalJSONAndMediaDiagnostics(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Errorf("decode request: %v", err)
			return
		}
		messages := body["messages"].([]any)
		content := messages[0].(map[string]any)["content"].([]any)
		if len(content) != 4 {
			t.Errorf("expected text/image/audio/video parts, got %#v", content)
		}
		for _, expected := range []string{"text", "image_url", "input_audio", "video_url"} {
			found := false
			for _, item := range content {
				if _, ok := item.(map[string]any)[expected]; ok {
					found = true
				}
			}
			if !found {
				t.Errorf("missing canonical part encoding %q", expected)
			}
		}
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = io.WriteString(w, "data: {\"type\":\"response.output_text.delta\",\"delta\":\"ok\"}\n\n")
		_, _ = io.WriteString(w, "data: [DONE]\n\n")
	}))
	defer server.Close()
	a := New(2)
	var events []Event
	err := a.Execute(context.Background(), Command{RunID: "run", AttemptID: "attempt", Payload: map[string]any{
		"url": server.URL, "body": map[string]any{"messages": []any{map[string]any{"content": []any{
			map[string]any{"type": "text", "text": "caption"}, map[string]any{"image_url": map[string]any{"url": "data:image/png;base64,AA=="}},
			map[string]any{"input_audio": map[string]any{"data": "AA==", "format": "wav"}}, map[string]any{"video_url": map[string]any{"url": "data:video/mp4;base64,AA=="}},
		}}}}, "media": []any{map[string]any{"kind": "image", "locator": "media/image.png", "encoding": "data-uri", "size_bytes": 1}},
	}}, func(event Event) error { events = append(events, event); return nil })
	if err != nil {
		t.Fatal(err)
	}
	if events[0].Payload["media"] == nil {
		t.Fatal("media diagnostics missing from started event")
	}
	if events[1].Payload["text"] != "ok" {
		t.Fatalf("unexpected multimodal response: %#v", events)
	}
}

func TestExecuteMultipartAudioRequest(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reader, err := r.MultipartReader()
		if err != nil {
			t.Fatalf("multipart: %v", err)
		}
		seenFile, seenModel := false, false
		for {
			part, nextErr := reader.NextPart()
			if nextErr == io.EOF {
				break
			}
			if nextErr != nil {
				t.Fatal(nextErr)
			}
			data, _ := io.ReadAll(part)
			if part.FormName() == "model" && string(data) == "audio-model" {
				seenModel = true
			}
			if part.FormName() == "file" && part.FileName() == "sample.wav" && string(data) == "RIFFaudio" {
				seenFile = true
			}
		}
		if !seenFile || !seenModel {
			t.Fatalf("multipart fields lost: file=%v model=%v", seenFile, seenModel)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"text":"transcribed"}`)
	}))
	defer server.Close()
	a := New(1)
	encoded := base64.StdEncoding.EncodeToString([]byte("RIFFaudio"))
	var events []Event
	err := a.Execute(context.Background(), Command{RunID: "run", AttemptID: "audio", Payload: map[string]any{
		"url": server.URL, "multipart": map[string]any{"fields": map[string]any{"model": "audio-model"}, "files": []any{map[string]any{"field": "file", "filename": "sample.wav", "content_type": "audio/wav", "data_base64": encoded}}},
	}}, func(event Event) error { events = append(events, event); return nil })
	if err != nil {
		t.Fatal(err)
	}
	if len(events) != 3 || events[1].Payload["text"] != "transcribed" {
		t.Fatalf("unexpected transcription events: %#v", events)
	}
}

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
	if err != nil {
		t.Fatal(err)
	}
	if len(events) != 3 || events[0].Kind != "started" || events[1].Kind != "delta" || events[2].Kind != "completed" {
		t.Fatalf("unexpected events: %#v", events)
	}
	if events[2].Payload["ttft_ns"] == nil {
		t.Fatal("missing TTFT")
	}
}

func TestExecuteUsesServerUsageAndRunSequence(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = io.WriteString(w, "data: {\"choices\":[{\"delta\":{\"content\":\"hello\"}}]}\n\n")
		_, _ = io.WriteString(w, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":5,\"completion_tokens\":7,\"total_tokens\":12}}\n\n")
		_, _ = io.WriteString(w, "data: [DONE]\n\n")
	}))
	defer server.Close()

	a := New(1)
	var events []Event
	if err := a.Execute(context.Background(), Command{RunID: "run", AttemptID: "attempt", Payload: map[string]any{
		"url": server.URL, "body": map[string]any{},
	}}, func(event Event) error {
		events = append(events, event)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if got := events[len(events)-1].Payload["completion_tokens"]; got != float64(7) {
		t.Fatalf("expected server completion usage, got %#v", got)
	}
	if got := events[len(events)-1].Payload["prompt_tokens"]; got != float64(5) {
		t.Fatalf("expected server prompt usage, got %#v", got)
	}
	for index, event := range events {
		if event.Sequence != int64(index) {
			t.Fatalf("event sequence %d at index %d", event.Sequence, index)
		}
	}
}

func TestServeJSONLWaitsForWorkersBeforeStop(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = io.WriteString(w, "data: {\"choices\":[{\"delta\":{\"content\":\"ok\"}}]}\n\n")
		_, _ = io.WriteString(w, "data: [DONE]\n\n")
	}))
	defer server.Close()

	input := fmt.Sprintf("{\"kind\":\"start\",\"run_id\":\"run\"}\n{\"kind\":\"execute\",\"run_id\":\"run\",\"trial_id\":\"trial\",\"attempt_id\":\"attempt\",\"payload\":{\"url\":%q,\"body\":{}}}\n{\"kind\":\"stop\",\"run_id\":\"run\"}\n", server.URL)
	var output bytes.Buffer
	if err := ServeJSONL(context.Background(), strings.NewReader(input), &output); err != nil {
		t.Fatal(err)
	}
	var events []Event
	for _, line := range strings.Split(strings.TrimSpace(output.String()), "\n") {
		var event Event
		if err := json.Unmarshal([]byte(line), &event); err != nil {
			t.Fatal(err)
		}
		events = append(events, event)
	}
	if len(events) != 4 || events[0].Kind != "ready" || events[1].Kind != "started" || events[2].Kind != "delta" || events[3].Kind != "completed" {
		t.Fatalf("worker stopped before completion: %#v", events)
	}
}

func TestServeJSONLRejectsUnknownCommand(t *testing.T) {
	var output bytes.Buffer
	err := ServeJSONL(context.Background(), strings.NewReader("{\"kind\":\"unknown\",\"run_id\":\"run\"}\n"), &output)
	if err == nil || !strings.Contains(err.Error(), "unsupported runtime command kind") {
		t.Fatalf("expected explicit command error, got %v", err)
	}
}

func TestCancelStopsInFlightRequest(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() }))
	defer server.Close()
	a := New(1)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	started := make(chan struct{})
	go func() {
		done <- a.Execute(ctx, Command{RunID: "run", AttemptID: "attempt", Payload: map[string]any{"url": server.URL, "body": json.RawMessage(`{}`)}}, func(event Event) error {
			if event.Kind == "started" {
				close(started)
			}
			return nil
		})
	}()
	<-started
	a.Cancel("run", "attempt")
	if err := <-done; err == nil || !strings.Contains(err.Error(), "context canceled") {
		t.Fatalf("expected cancellation, got %v", err)
	}
}
