// Controlled OpenAI mock for comparing real benchmark clients. It records send
// boundaries; these are not client receive or network-interface timestamps.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"strings"
	"sync"
	"time"
)

type Profile struct {
	ID               string `json:"id"`
	TTFTMS           int    `json:"ttft_ms"`
	GapMS            int    `json:"gap_ms"`
	OutputTokens     int    `json:"output_tokens"`
	InputTokens      int    `json:"input_tokens"`
	FirstChunkTokens int    `json:"first_chunk_tokens"`
	RoleFrame        bool   `json:"role_frame"`
	FinishFrame      bool   `json:"finish_frame"`
	UsageTailMS      int    `json:"usage_tail_ms"`
	DoneTailMS       int    `json:"done_tail_ms"`
	UsageSeparate    bool   `json:"usage_separate"`
	FailEvery        int    `json:"fail_every"`
	ProbeRequests    int    `json:"probe_requests"`
}

type Record struct {
	Ordinal         int       `json:"ordinal"`
	Probe           bool      `json:"probe"`
	BodySHA256      string    `json:"body_sha256"`
	Prompt          string    `json:"prompt"`
	Stream          bool      `json:"stream"`
	RequestedTokens int       `json:"requested_tokens"`
	Status          int       `json:"status"`
	Cancelled       bool      `json:"cancelled"`
	ContentMS       []float64 `json:"content_ms"`
	ChunkTokens     []int     `json:"chunk_tokens"`
	LastJSONMS      float64   `json:"last_json_ms"`
	DoneMS          float64   `json:"done_ms"`
	CompletedMS     float64   `json:"completed_ms"`
}

type RunLedger struct {
	Profile Profile   `json:"profile"`
	Records []*Record `json:"records"`
	mu      sync.Mutex
}

type Mock struct {
	mu   sync.Mutex
	runs map[string]*RunLedger
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func (m *Mock) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path == "/health" {
		writeJSON(w, 200, map[string]bool{"ok": true})
		return
	}
	if r.URL.Path == "/control/runs" && r.Method == "POST" {
		var p Profile
		if json.NewDecoder(r.Body).Decode(&p) != nil || p.ID == "" || strings.Contains(p.ID, "/") || p.TTFTMS < 0 || p.GapMS < 0 || p.OutputTokens < 2 || p.InputTokens < 1 || p.UsageTailMS < 0 || p.DoneTailMS < 0 || p.ProbeRequests < 0 || p.FailEvery < 0 {
			writeJSON(w, 400, map[string]string{"error": "invalid profile"})
			return
		}
		if p.FirstChunkTokens == 0 {
			p.FirstChunkTokens = 1
		}
		if p.FirstChunkTokens >= p.OutputTokens || p.FirstChunkTokens < 1 {
			writeJSON(w, 400, map[string]string{"error": "invalid first chunk"})
			return
		}
		m.mu.Lock()
		if _, ok := m.runs[p.ID]; ok {
			m.mu.Unlock()
			writeJSON(w, 409, map[string]string{"error": "run already exists"})
			return
		}
		m.runs[p.ID] = &RunLedger{Profile: p, Records: make([]*Record, 0)}
		m.mu.Unlock()
		writeJSON(w, 201, p)
		return
	}
	if strings.HasPrefix(r.URL.Path, "/control/runs/") {
		m.mu.Lock()
		run := m.runs[strings.TrimPrefix(r.URL.Path, "/control/runs/")]
		m.mu.Unlock()
		if run == nil {
			writeJSON(w, 404, map[string]string{"error": "unknown run"})
			return
		}
		run.mu.Lock()
		defer run.mu.Unlock()
		writeJSON(w, 200, run)
		return
	}
	if strings.HasSuffix(r.URL.Path, "/models") {
		writeJSON(w, 200, map[string]any{"object": "list", "data": []any{map[string]string{"id": "mock-model", "object": "model", "owned_by": "controlled-mock"}}})
		return
	}
	parts := strings.Split(strings.Trim(r.URL.Path, "/"), "/")
	if len(parts) < 4 || parts[0] != "runs" || r.Method != "POST" || !(strings.HasSuffix(r.URL.Path, "/chat/completions") || strings.HasSuffix(r.URL.Path, "/completions")) {
		writeJSON(w, 404, map[string]string{"error": "unsupported endpoint"})
		return
	}
	m.mu.Lock()
	run := m.runs[parts[1]]
	m.mu.Unlock()
	if run == nil {
		writeJSON(w, 404, map[string]string{"error": "unknown run"})
		return
	}
	body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
	if err != nil {
		writeJSON(w, 400, map[string]string{"error": "body read"})
		return
	}
	var req struct {
		Stream   bool   `json:"stream"`
		Prompt   string `json:"prompt"`
		Messages []struct {
			Role    string          `json:"role"`
			Content json.RawMessage `json:"content"`
		} `json:"messages"`
		MaxTokens           int `json:"max_tokens"`
		MaxCompletionTokens int `json:"max_completion_tokens"`
	}
	if json.Unmarshal(body, &req) != nil {
		writeJSON(w, 400, map[string]string{"error": "invalid request"})
		return
	}
	prompt := req.Prompt
	for _, msg := range req.Messages {
		if msg.Role == "user" {
			var text string
			if len(msg.Content) > 0 && msg.Content[0] == '"' {
				if json.Unmarshal(msg.Content, &text) != nil {
					writeJSON(w, 400, map[string]string{"error": "invalid text content"})
					return
				}
			} else {
				var content []struct {
					Type string `json:"type"`
					Text string `json:"text"`
				}
				if json.Unmarshal(msg.Content, &content) != nil {
					writeJSON(w, 400, map[string]string{"error": "invalid content parts"})
					return
				}
				for _, part := range content {
					if part.Type != "text" {
						writeJSON(w, 400, map[string]string{"error": "mock supports text parts only"})
						return
					}
					text += part.Text
				}
			}
			prompt += text
		}
	}
	requested := req.MaxTokens
	if requested == 0 {
		requested = req.MaxCompletionTokens
	}
	hash := sha256.Sum256(body)
	run.mu.Lock()
	ordinal := len(run.Records) + 1
	rec := &Record{Ordinal: ordinal, Probe: ordinal <= run.Profile.ProbeRequests, BodySHA256: hex.EncodeToString(hash[:]), Prompt: prompt, Stream: req.Stream, RequestedTokens: requested, ContentMS: make([]float64, 0), ChunkTokens: make([]int, 0)}
	run.Records = append(run.Records, rec)
	run.mu.Unlock()
	p := run.Profile
	start := time.Now()
	elapsed := func() float64 { return float64(time.Since(start).Nanoseconds()) / 1e6 }
	set := func(fn func()) { run.mu.Lock(); fn(); run.mu.Unlock() }
	defer func() { set(func() { rec.CompletedMS = elapsed(); rec.Cancelled = r.Context().Err() != nil }) }()
	if !rec.Probe && p.FailEvery > 0 && (ordinal-p.ProbeRequests)%p.FailEvery == 0 {
		set(func() { rec.Status = 500 })
		writeJSON(w, 500, map[string]any{"error": map[string]string{"message": "controlled failure", "type": "mock_failure"}})
		return
	}
	set(func() { rec.Status = 200 })
	wait := func(ms int) bool {
		timer := time.NewTimer(time.Until(start.Add(time.Duration(ms) * time.Millisecond)))
		defer timer.Stop()
		select {
		case <-timer.C:
			return true
		case <-r.Context().Done():
			return false
		}
	}
	usage := map[string]int{"prompt_tokens": p.InputTokens, "completion_tokens": p.OutputTokens, "total_tokens": p.InputTokens + p.OutputTokens}
	chat := strings.HasSuffix(r.URL.Path, "/chat/completions")
	chunks := p.OutputTokens - p.FirstChunkTokens + 1
	lastTarget := p.TTFTMS + (chunks-1)*p.GapMS
	if !req.Stream {
		if !wait(lastTarget + p.UsageTailMS + p.DoneTailMS) {
			return
		}
		choice := map[string]any{"index": 0, "finish_reason": "length"}
		if chat {
			choice["message"] = map[string]string{"role": "assistant", "content": strings.Repeat(" A", p.OutputTokens)}
		} else {
			choice["text"] = strings.Repeat(" A", p.OutputTokens)
		}
		writeJSON(w, 200, map[string]any{"id": "mock", "model": "mock-model", "object": "chat.completion", "choices": []any{choice}, "usage": usage})
		set(func() {
			rec.ContentMS = append(rec.ContentMS, elapsed())
			rec.ChunkTokens = append(rec.ChunkTokens, p.OutputTokens)
			rec.LastJSONMS = elapsed()
			rec.DoneMS = elapsed()
		})
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.WriteHeader(200)
	flusher, ok := w.(http.Flusher)
	if !ok {
		return
	}
	frame := func(v any) bool {
		b, _ := json.Marshal(v)
		if _, err := fmt.Fprintf(w, "data: %s\n\n", b); err != nil {
			return false
		}
		flusher.Flush()
		set(func() { rec.LastJSONMS = elapsed() })
		return true
	}
	chunk := func(content string, finish any, u any) any {
		choice := map[string]any{"index": 0, "finish_reason": finish}
		if chat {
			choice["delta"] = map[string]string{"content": content}
		} else {
			choice["text"] = content
		}
		v := map[string]any{"id": "mock", "model": "mock-model", "object": "chat.completion.chunk", "choices": []any{choice}}
		if u != nil {
			v["usage"] = u
		}
		return v
	}
	if p.RoleFrame {
		if !frame(map[string]any{"id": "mock", "choices": []any{map[string]any{"index": 0, "delta": map[string]string{"role": "assistant"}, "finish_reason": nil}}}) {
			return
		}
	}
	for i := 0; i < chunks; i++ {
		if !wait(p.TTFTMS + i*p.GapMS) {
			return
		}
		n := 1
		if i == 0 {
			n = p.FirstChunkTokens
		}
		var u any
		var finish any
		if i == chunks-1 && !p.UsageSeparate {
			u = usage
		}
		if i == chunks-1 && !p.FinishFrame {
			finish = "length"
		}
		if !frame(chunk(strings.Repeat(" A", n), finish, u)) {
			return
		}
		set(func() { rec.ContentMS = append(rec.ContentMS, elapsed()); rec.ChunkTokens = append(rec.ChunkTokens, n) })
	}
	if p.FinishFrame {
		if !frame(chunk("", "length", nil)) {
			return
		}
	}
	if p.UsageSeparate {
		if !wait(lastTarget + p.UsageTailMS) {
			return
		}
		if !frame(map[string]any{"id": "mock", "choices": []any{}, "usage": usage}) {
			return
		}
	}
	if !wait(lastTarget + p.UsageTailMS + p.DoneTailMS) {
		return
	}
	if _, err := fmt.Fprint(w, "data: [DONE]\n\n"); err != nil {
		return
	}
	flusher.Flush()
	set(func() { rec.DoneMS = elapsed() })
}

func main() {
	listen := flag.String("listen", "127.0.0.1:0", "loopback listen address")
	flag.Parse()
	l, err := net.Listen("tcp", *listen)
	if err != nil {
		panic(err)
	}
	fmt.Printf("http://%s\n", l.Addr())
	s := &http.Server{Handler: &Mock{runs: make(map[string]*RunLedger)}, ReadHeaderTimeout: 5 * time.Second}
	if err = s.Serve(l); err != nil && err != http.ErrServerClosed {
		panic(err)
	}
}
