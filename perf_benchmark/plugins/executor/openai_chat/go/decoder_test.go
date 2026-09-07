package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	host "perf-benchmark/runtime/goprocess"
)

func execute(t *testing.T, stream string, plan host.Plan) host.Outcome {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, stream) }))
	defer server.Close()
	h := host.NewHTTP()
	defer h.Close()
	command := host.Command{ConnectionScope: "trial", URL: server.URL, Method: "POST", Stream: true, Retain: true, Timeout: 2, Plan: plan}
	return h.Execute(context.Background(), command, nil, newDecoder(command))
}

func TestStreamFramingAndFailures(t *testing.T) {
	prefix := "data: {\"choices\":[{\"delta\":{\"content\":\"你好\"}}],\"usage\":{\"completion_tokens\":2}}\n\n"
	for _, test := range []struct{ tail, status, failure string }{
		{"data: [DONE]\n\n", "succeeded", ""},
		{"", "failed", "IncompleteResponse"},
		{"data: [DONE]", "failed", "IncompleteResponse"},
		{"data: [DONE]\n", "failed", "IncompleteResponse"},
		{"data: {secret}\n\n", "failed", "ProtocolError"},
		{"data: {\"error\":{\"message\":\"secret\"}}\n\n", "failed", "ProtocolError"},
		{"data: {} garbage\n\n", "failed", "ProtocolError"},
		{"data: " + strings.Repeat("x", 1024*1024) + "\n\n", "failed", "ProtocolError"},
	} {
		t.Run(test.tail[:min(len(test.tail), 30)], func(t *testing.T) {
			result := execute(t, prefix+test.tail, host.Plan{})
			if result.Status != test.status || result.Error != test.failure || len(result.Samples) != 1 || result.OutputChars != 2 || result.Usage["completion_tokens"] != 2 {
				t.Fatalf("%+v", result)
			}
			if *result.StartedNS > result.Samples[0][1] || result.Samples[0][1] > *result.CompletedNS {
				t.Fatal("timestamps", result)
			}
		})
	}
	empty := execute(t, "data: [DONE]\n\n", host.Plan{})
	if empty.Status != "failed" || empty.Error != "ProtocolError" {
		t.Fatalf("%+v", empty)
	}
}

func TestControlsAndPartialContinuation(t *testing.T) {
	count := int64(2)
	result := execute(t, "data: {\"usage\":{\"completion_tokens\":99}}\n\n"+strings.Repeat("data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n", 5), host.Plan{AfterOutputs: &count, Action: "cancel"})
	if result.Status != "cancelled" || len(result.Samples) != 2 || result.Origin != "scenario" {
		t.Fatalf("%+v", result)
	}
	if *result.TriggerNS > *result.DecisionNS || *result.DecisionNS > *result.AppliedNS {
		t.Fatal(result)
	}
	var message map[string]any
	if err := json.Unmarshal(result.Continuation, &message); err != nil || message["content"] != "xx" {
		t.Fatal(message, err)
	}
	d := newDecoder(host.Command{Stream: true, Retain: true})
	_, _, err := d.Feed([]byte(`{"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call","function":{"name":"lookup","arguments":"{"}}]}}]}`), true)
	if err != nil {
		t.Fatal(err)
	}
	content, err := d.Finish("cancelled")
	if err != nil || content.Valid || content.Continuation != nil {
		t.Fatal(content, err)
	}
}

func TestToolReasoningAndUsage(t *testing.T) {
	d := newDecoder(host.Command{Stream: true, Retain: true})
	for _, value := range []string{
		`{"choices":[{"delta":{"reasoning_content":"想","tool_calls":[{"index":1,"id":"b","function":{"name":"foo","arguments":"{"}}]}}]}`,
		`{"choices":[{"delta":{"content":"好","tool_calls":[{"index":1,"function":{"arguments":"}"}}]},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":4,"completion_tokens":2,"total_tokens":6,"prompt_tokens_details":{"cached_tokens":3}}}`,
		`[DONE]`,
	} {
		if _, _, err := d.Feed([]byte(value), true); err != nil {
			t.Fatal(err)
		}
	}
	result, err := d.Finish("succeeded")
	var message map[string]any
	json.Unmarshal(result.Continuation, &message)
	if err != nil || result.Chars != 7 || result.Usage["cached_tokens"] != 3 || message["reasoning_content"] != "想" || message["content"] != "好" {
		t.Fatal(result, message, err)
	}
	tool := message["tool_calls"].([]any)[0].(map[string]any)
	if tool["function"].(map[string]any)["arguments"] != "{}" {
		t.Fatal(tool)
	}
}

func TestTimerTimeoutAndHTTPFailure(t *testing.T) {
	for _, test := range []struct {
		name           string
		timeout        float64
		delay          *float64
		code           int
		status, origin string
	}{
		{"timer", 1, ptr(20.0), 200, "cancelled", "scenario"},
		{"timeout", 0.03, nil, 200, "failed", "transport"},
		{"service", 1, nil, 503, "failed", "service"},
	} {
		t.Run(test.name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.WriteHeader(test.code)
				if test.code != 200 {
					return
				}
				fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n")
				w.(http.Flusher).Flush()
				<-r.Context().Done()
			}))
			defer server.Close()
			h := host.NewHTTP()
			defer h.Close()
			cmd := host.Command{ConnectionScope: "trial", URL: server.URL, Method: "POST", Stream: true, Timeout: test.timeout, Plan: host.Plan{AfterFirstOutputMS: test.delay, Action: "cancel"}}
			result := h.Execute(context.Background(), cmd, nil, newDecoder(cmd))
			if result.Status != test.status || result.Origin != test.origin {
				t.Fatalf("%+v", result)
			}
			if test.delay != nil && *result.TriggerNS != result.Samples[0][1]+20_000_000 {
				t.Fatal(result)
			}
		})
	}
}
func ptr[T any](value T) *T { return &value }

func TestExternalCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { cancel(); <-r.Context().Done() }))
	defer server.Close()
	h := host.NewHTTP()
	defer h.Close()
	cmd := host.Command{ConnectionScope: "trial", URL: server.URL, Method: "POST", Timeout: 2, Stream: true}
	result := h.Execute(ctx, cmd, nil, newDecoder(cmd))
	if result.Status != "cancelled" || result.Origin != "client" || result.Retryable {
		t.Fatal(result)
	}
}

func TestTimeoutBeforeHTTPStartsIsTransportFailure(t *testing.T) {
	h := host.NewHTTP()
	defer h.Close()
	cmd := host.Command{ConnectionScope: "trial", URL: "http://127.0.0.1:1", Method: "POST", Timeout: 1e-12, Stream: true}
	result := h.Execute(context.Background(), cmd, nil, newDecoder(cmd))
	if result.Status != "failed" || result.Error != "TimeoutError" || result.Origin != "transport" || !result.Retryable || result.StartedNS != nil {
		t.Fatal(result)
	}
}

// Parsing delay never shifts the timestamp of bytes already returned by net/http.
type delayed struct{ *chatDecoder }

func (d delayed) Feed(value []byte, stream bool) (int64, bool, error) {
	time.Sleep(20 * time.Millisecond)
	return d.chatDecoder.Feed(value, stream)
}
func TestParsingTimeExcluded(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\ndata: [DONE]\n\n")
	}))
	defer server.Close()
	h := host.NewHTTP()
	defer h.Close()
	cmd := host.Command{ConnectionScope: "trial", URL: server.URL, Method: "POST", Timeout: 2, Stream: true}
	result := h.Execute(context.Background(), cmd, nil, delayed{newDecoder(cmd)})
	if result.Status != "succeeded" || host.Now()-*result.CompletedNS < 35_000_000 {
		t.Fatal(result)
	}
}
