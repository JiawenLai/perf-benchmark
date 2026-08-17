package goadapter

// A small JSONL Runtime Adapter. Scheduling boundaries remain owned by the
// Python coordinator; this package only owns HTTP transport and stream timing.

import (
	"bufio"
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"net/textproto"
	"runtime"
	"strings"
	"sync"
	"time"
)

type Command struct {
	Kind      string         `json:"kind"`
	RunID     string         `json:"run_id"`
	TrialID   string         `json:"trial_id,omitempty"`
	AttemptID string         `json:"attempt_id,omitempty"`
	Payload   map[string]any `json:"payload,omitempty"`
}

type Event struct {
	Kind         string         `json:"kind"`
	RunID        string         `json:"run_id"`
	Sequence     int64          `json:"sequence"`
	TrialID      string         `json:"trial_id,omitempty"`
	AttemptID    string         `json:"attempt_id,omitempty"`
	Payload      map[string]any `json:"payload,omitempty"`
	ErrorCode    string         `json:"error_code,omitempty"`
	ErrorMessage string         `json:"error_message,omitempty"`
}

type Adapter struct {
	client   *http.Client
	mu       sync.Mutex
	active   map[string]context.CancelFunc
	sequence map[string]int64
}

// These values can be replaced by release builds with -ldflags without
// changing the wire contract. Development builds remain explicitly marked.
var (
	BuildVersion = "dev"
	BuildCommit  = "unknown"
)

func New(maxConnections int) *Adapter {
	transport := &http.Transport{MaxConnsPerHost: maxConnections, MaxIdleConnsPerHost: maxConnections}
	return &Adapter{client: &http.Client{Transport: transport}, active: map[string]context.CancelFunc{}, sequence: map[string]int64{}}
}

func (a *Adapter) Close() error {
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, cancel := range a.active {
		cancel()
	}
	if transport, ok := a.client.Transport.(interface{ CloseIdleConnections() }); ok {
		transport.CloseIdleConnections()
	}
	return nil
}

func (a *Adapter) next(key string) int64 {
	a.mu.Lock()
	defer a.mu.Unlock()
	n := a.sequence[key]
	a.sequence[key] = n + 1
	return n
}

func (a *Adapter) Execute(parent context.Context, command Command, emit func(Event) error) error {
	urlValue, _ := command.Payload["url"].(string)
	if urlValue == "" {
		return errors.New("runtime request URL is required")
	}
	method := "POST"
	if value, ok := command.Payload["method"].(string); ok && value != "" {
		method = value
	}
	body, contentType, err := encodeBody(command.Payload)
	if err != nil {
		return fmt.Errorf("encode request body: %w", err)
	}
	ctx, cancel := context.WithCancel(parent)
	key := command.RunID + "\x00" + command.AttemptID
	a.mu.Lock()
	a.active[key] = cancel
	a.mu.Unlock()
	defer func() {
		a.mu.Lock()
		delete(a.active, key)
		a.mu.Unlock()
		cancel()
	}()
	started := time.Now()
	request, err := http.NewRequestWithContext(ctx, method, urlValue, bytes.NewReader(body))
	if err != nil {
		return err
	}
	request.Header.Set("Content-Type", contentType)
	if requested, ok := command.Payload["content_type"].(string); ok && requested != "" && !strings.HasPrefix(contentType, "multipart/") {
		request.Header.Set("Content-Type", requested)
	}
	if headers, ok := command.Payload["headers"].(map[string]any); ok {
		for name, value := range headers {
			if text, ok := value.(string); ok {
				request.Header.Set(name, text)
			}
		}
	}
	startedPayload := map[string]any{"sent_at_ns": started.UnixNano(), "content_type": contentType}
	if media, ok := command.Payload["media"]; ok {
		startedPayload["media"] = media
	}
	if err := emit(a.event(command, "started", startedPayload)); err != nil {
		return err
	}
	response, err := a.client.Do(request)
	if err != nil {
		if errors.Is(err, context.Canceled) {
			_ = emit(a.event(command, "cancelled", map[string]any{"transport_ns": time.Since(started).Nanoseconds()}))
		}
		if errors.Is(err, context.Canceled) {
			return err
		}
		return a.fail(command, emit, "transport_error", err)
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		data, _ := io.ReadAll(io.LimitReader(response.Body, 64*1024))
		return a.fail(command, emit, "http_error", fmt.Errorf("HTTP %d: %s", response.StatusCode, strings.TrimSpace(string(data))))
	}
	firstDelta := time.Time{}
	completion := 0
	usageMetrics := map[string]any{}
	if !strings.Contains(strings.ToLower(response.Header.Get("Content-Type")), "text/event-stream") {
		data, readErr := io.ReadAll(io.LimitReader(response.Body, 64*1024*1024))
		if readErr != nil {
			return a.fail(command, emit, "stream_error", readErr)
		}
		var value map[string]any
		if err := json.Unmarshal(data, &value); err != nil {
			return a.fail(command, emit, "protocol_error", fmt.Errorf("invalid JSON response: %w", err))
		}
		if usage, ok := value["usage"].(map[string]any); ok {
			for _, name := range []string{"prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"} {
				if metric, present := usage[name]; present {
					usageMetrics[name] = metric
				}
			}
		}
		if text := responseText(value); text != "" {
			firstDelta = time.Now()
			completion++
			if err := emit(a.event(command, "delta", map[string]any{"text": text, "offset_ns": time.Since(started).Nanoseconds()})); err != nil {
				return err
			}
		}
	} else {
		scanner := bufio.NewScanner(response.Body)
		scanner.Buffer(make([]byte, 4096), 8*1024*1024)
		for scanner.Scan() {
			line := scanner.Text()
			if !strings.HasPrefix(line, "data:") {
				continue
			}
			data := strings.TrimSpace(strings.TrimPrefix(line, "data:"))
			if data == "[DONE]" {
				break
			}
			var value map[string]any
			if err := json.Unmarshal([]byte(data), &value); err != nil {
				return a.fail(command, emit, "protocol_error", fmt.Errorf("invalid SSE JSON: %w", err))
			}
			if usage, ok := value["usage"].(map[string]any); ok {
				for _, name := range []string{"prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"} {
					if metric, present := usage[name]; present {
						usageMetrics[name] = metric
					}
				}
			}
			text := responseText(value)
			if text == "" {
				continue
			}
			if firstDelta.IsZero() {
				firstDelta = time.Now()
			}
			completion++
			if err := emit(a.event(command, "delta", map[string]any{"text": text, "offset_ns": time.Since(started).Nanoseconds()})); err != nil {
				return err
			}
		}
		if err := scanner.Err(); err != nil {
			if errors.Is(err, context.Canceled) {
				_ = emit(a.event(command, "cancelled", map[string]any{"transport_ns": time.Since(started).Nanoseconds()}))
				return err
			}
			return a.fail(command, emit, "stream_error", err)
		}
	}
	metrics := map[string]any{"transport_ns": time.Since(started).Nanoseconds(), "completion_tokens": completion}
	for name, value := range usageMetrics {
		if name == "completion_tokens" || name == "prompt_tokens" || name == "total_tokens" || name == "cached_tokens" {
			metrics[name] = value
		}
	}
	if !firstDelta.IsZero() {
		metrics["ttft_ns"] = firstDelta.Sub(started).Nanoseconds()
	}
	return emit(a.event(command, "completed", metrics))
}

func (a *Adapter) Cancel(runID, attemptID string) {
	a.mu.Lock()
	if cancel := a.active[runID+"\x00"+attemptID]; cancel != nil {
		cancel()
	}
	a.mu.Unlock()
}
func (a *Adapter) event(c Command, kind string, payload map[string]any) Event {
	return Event{Kind: kind, RunID: c.RunID, TrialID: c.TrialID, AttemptID: c.AttemptID, Sequence: a.next(c.RunID), Payload: payload}
}
func (a *Adapter) fail(c Command, emit func(Event) error, code string, err error) error {
	_ = emit(Event{Kind: "failed", RunID: c.RunID, TrialID: c.TrialID, AttemptID: c.AttemptID, Sequence: a.next(c.RunID), ErrorCode: code, ErrorMessage: err.Error()})
	return err
}
func responseText(value map[string]any) string {
	if text, ok := value["text"].(string); ok {
		return text
	}
	if delta, ok := value["delta"].(string); ok {
		return delta
	}
	choices, _ := value["choices"].([]any)
	if len(choices) == 0 {
		return ""
	}
	choice, _ := choices[0].(map[string]any)
	delta, _ := choice["delta"].(map[string]any)
	if text, ok := delta["content"].(string); ok {
		return text
	}
	if parts, ok := delta["content"].([]any); ok {
		var builder strings.Builder
		for _, raw := range parts {
			if part, ok := raw.(map[string]any); ok {
				if text, ok := part["text"].(string); ok {
					builder.WriteString(text)
				}
			}
		}
		return builder.String()
	}
	return ""
}

func encodeBody(payload map[string]any) ([]byte, string, error) {
	if raw, ok := payload["multipart"].(map[string]any); ok {
		var buffer bytes.Buffer
		writer := multipart.NewWriter(&buffer)
		if fields, ok := raw["fields"].(map[string]any); ok {
			for name, value := range fields {
				text, ok := value.(string)
				if !ok {
					return nil, "", fmt.Errorf("multipart field %q must be text", name)
				}
				if err := writer.WriteField(name, text); err != nil {
					return nil, "", err
				}
			}
		}
		if files, ok := raw["files"].([]any); ok {
			for _, item := range files {
				file, ok := item.(map[string]any)
				if !ok {
					return nil, "", errors.New("multipart file must be an object")
				}
				field, _ := file["field"].(string)
				filename, _ := file["filename"].(string)
				mime, _ := file["content_type"].(string)
				encoded, _ := file["data_base64"].(string)
				if field == "" || filename == "" || encoded == "" {
					return nil, "", errors.New("multipart file requires field, filename and data_base64")
				}
				data, err := base64.StdEncoding.DecodeString(encoded)
				if err != nil {
					return nil, "", fmt.Errorf("decode multipart file %q: %w", filename, err)
				}
				header := make(textproto.MIMEHeader)
				header.Set("Content-Disposition", fmt.Sprintf(`form-data; name="%s"; filename="%s"`, field, filename))
				if mime != "" {
					header.Set("Content-Type", mime)
				}
				part, err := writer.CreatePart(header)
				if err != nil {
					return nil, "", err
				}
				if _, err = part.Write(data); err != nil {
					return nil, "", err
				}
			}
		}
		if err := writer.Close(); err != nil {
			return nil, "", err
		}
		return buffer.Bytes(), writer.FormDataContentType(), nil
	}
	body, err := json.Marshal(payload["body"])
	return body, "application/json", err
}

func BuildInfo() map[string]any {
	return map[string]any{
		"runtime":       "go",
		"go_version":    runtime.Version(),
		"compiler":      runtime.Compiler,
		"goos":          runtime.GOOS,
		"goarch":        runtime.GOARCH,
		"adapter":       "http-stream-v1",
		"build_version": BuildVersion,
		"build_commit":  BuildCommit,
		"capabilities":  []string{"http-json", "sse-stream", "cancel", "connection-pool"},
	}
}

func ServeJSONL(ctx context.Context, input io.Reader, output io.Writer) error {
	adapter := New(64)
	defer adapter.Close()
	var writeMu sync.Mutex
	var workers sync.WaitGroup
	emit := func(event Event) error {
		writeMu.Lock()
		defer writeMu.Unlock()
		data, err := json.Marshal(event)
		if err != nil {
			return err
		}
		_, err = fmt.Fprintln(output, string(data))
		return err
	}
	scanner := bufio.NewScanner(input)
	scanner.Buffer(make([]byte, 4096), 8*1024*1024)
	for scanner.Scan() {
		var command Command
		if err := json.Unmarshal(scanner.Bytes(), &command); err != nil {
			return err
		}
		switch command.Kind {
		case "start":
			if err := emit(Event{Kind: "ready", RunID: command.RunID, Sequence: adapter.next(command.RunID), Payload: BuildInfo()}); err != nil {
				return err
			}
		case "health":
			if err := emit(Event{Kind: "health", RunID: command.RunID, Sequence: adapter.next(command.RunID), Payload: BuildInfo()}); err != nil {
				return err
			}
		case "execute":
			workers.Add(1)
			go func(c Command) {
				defer workers.Done()
				_ = adapter.Execute(ctx, c, emit)
			}(command)
		case "cancel":
			adapter.Cancel(command.RunID, command.AttemptID)
		case "stop":
			workers.Wait()
			return nil
		default:
			return fmt.Errorf("unsupported runtime command kind %q", command.Kind)
		}
	}
	workers.Wait()
	return scanner.Err()
}
