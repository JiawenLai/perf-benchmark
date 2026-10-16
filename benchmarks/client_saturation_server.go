// A process-isolated reference peer. Keep its request path independent of Python
// GC and run the OTLP sink in a different process from the inference fixture.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"sort"
	"strings"
	"sync"
	"syscall"
	"time"

	"perf-benchmark-fixtures/clock"
)

const text = "你abcdefg"

var event = []byte("data: {\"choices\":[{\"delta\":{\"content\":\"" + text + "\"}}]}\n\n")
var emptyEvent = []byte("data: {\"choices\":[{\"delta\":{\"role\":\"assistant\",\"content\":\"\"}}]}\n\n")

type fixture struct {
	sync.Mutex
	start, end, events, bytes, requests, live, disconnects int64
	counts                                                 [2]int64
	writes                                                 [2]float64
	lags                                                   []float64
	late                                                   int64
	chunks                                                 int
	rate                                                   float64
	framing, fault, mode                                   string
	otlpBodies                                             []otlpBody
	otlpBytes, otlpDropped, otlpReadErrors                 int64
}

// This independent process retains bounded wire evidence. Decoding happens in
// Python after Observer shutdown, using its already installed official schema.
const otlpCaptureBytes = 64 << 20
const otlpCaptureRequests = 4096

type otlpBody struct {
	Body            []byte `json:"body"`
	ContentType     string `json:"content_type"`
	ContentEncoding string `json:"content_encoding"`
}

func (f *fixture) receiveOTLP(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 16<<20))
	f.Lock()
	defer f.Unlock()
	if err != nil {
		f.otlpReadErrors++
		http.Error(w, "invalid OTLP body", http.StatusBadRequest)
		return
	}
	f.requests++
	f.bytes += int64(len(body))
	if f.otlpBytes+int64(len(body)) <= otlpCaptureBytes && len(f.otlpBodies) < otlpCaptureRequests {
		contentType, encoding := r.Header.Get("Content-Type"), r.Header.Get("Content-Encoding")
		f.otlpBodies = append(f.otlpBodies, otlpBody{body, contentType[:min(128, len(contentType))], encoding[:min(128, len(encoding))]})
		f.otlpBytes += int64(len(body))
	} else {
		f.otlpDropped++
	}
	w.Header().Set("Content-Type", "application/x-protobuf")
}

func (f *fixture) otlpCapture(w http.ResponseWriter, r *http.Request) {
	f.Lock()
	value := map[string]any{"requests": f.requests, "bytes": f.bytes,
		"bodies": append([]otlpBody{}, f.otlpBodies...), "captured_bytes": f.otlpBytes,
		"dropped_requests": f.otlpDropped, "read_errors": f.otlpReadErrors,
		"byte_limit": otlpCaptureBytes, "request_limit": otlpCaptureRequests}
	f.Unlock()
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(value)
}

func cpuSeconds() float64 {
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		panic(err)
	}
	return float64(usage.Utime.Sec+usage.Stime.Sec) + float64(usage.Utime.Usec+usage.Stime.Usec)/1e6
}

func (f *fixture) snapshot(w http.ResponseWriter, r *http.Request) {
	f.Lock()
	lags := append([]float64(nil), f.lags...)
	sort.Float64s(lags)
	var lag any
	if len(lags) > 0 {
		lag = lags[min(len(lags)-1, int(float64(len(lags))*.99))]
	}
	value := map[string]any{
		"kind": "go-http-fixture-v1", "pid": os.Getpid(), "mode": f.mode,
		"events": f.events, "bytes": f.bytes, "requests": f.requests,
		"live_requests": f.live, "disconnects": f.disconnects,
		"write_count": f.counts, "write_ms": f.writes,
		"lag_us": lag, "late_events": f.late, "cpu_seconds": cpuSeconds(),
	}
	f.Unlock()
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(value)
}

func (f *fixture) begin(w http.ResponseWriter, r *http.Request) {
	var value struct{ Warmup, Duration float64 }
	if json.NewDecoder(r.Body).Decode(&value) != nil || value.Warmup <= 0 || value.Duration <= 0 {
		http.Error(w, "invalid window", http.StatusBadRequest)
		return
	}
	start := clock.Now() + int64(value.Warmup*1e9)
	end := start + int64(value.Duration*1e9)
	f.Lock()
	f.start, f.end = start, end
	f.Unlock()
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(map[string]int64{"start": start, "end": end})
}

func write(w http.ResponseWriter, value []byte) error {
	if _, err := w.Write(value); err != nil {
		return err
	}
	return http.NewResponseController(w).Flush()
}

func (f *fixture) complete(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Model    string
		Messages []json.RawMessage
		Stream   bool
	}
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 16<<20)).Decode(&body) != nil || body.Model != "benchmark" || len(body.Messages) == 0 {
		http.Error(w, "invalid request", http.StatusBadRequest)
		return
	}
	f.Lock()
	f.requests++
	if len(body.Messages) > 1 {
		f.live++
	}
	f.Unlock()
	if f.fault == "http" {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	usage := map[string]int{"prompt_tokens": 8, "completion_tokens": f.chunks, "total_tokens": f.chunks + 8}
	if !body.Stream {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"choices": []any{map[string]any{"message": map[string]string{"role": "assistant", "content": strings.Repeat(text, f.chunks)}}},
			"usage":   usage,
		})
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.WriteHeader(http.StatusOK)
	if http.NewResponseController(w).Flush() != nil {
		return
	}
	target := clock.Now()
	if write(w, emptyEvent) != nil {
		return
	}
	for sent := 0; sent < f.chunks; {
		count := 1
		if f.framing == "coalesced" {
			count = min(4, f.chunks-sent)
		}
		target += int64(float64(count) * 1e9 / f.rate)
		timer := time.NewTimer(time.Duration(max(0, target-clock.Now())))
		select {
		case <-timer.C:
		case <-r.Context().Done():
			timer.Stop()
			f.Lock()
			f.disconnects++
			f.Unlock()
			return
		}
		payload := bytes.Repeat(event, count)
		before := clock.Now()
		var err error
		if f.framing == "split" {
			cut := bytes.Index(payload, []byte(text)) + 1
			err = write(w, payload[:cut])
			if err == nil {
				err = write(w, payload[cut:])
			}
		} else {
			err = write(w, payload)
		}
		after := clock.Now()
		if err != nil {
			f.Lock()
			f.disconnects++
			f.Unlock()
			return
		}
		f.Lock()
		if f.start <= before && before < f.end {
			phase := 0
			if before >= (f.start+f.end)/2 {
				phase = 1
			}
			f.counts[phase]++
			f.writes[phase] += float64(after-before) / 1e6
			f.events += int64(count)
			f.bytes += int64(len(payload))
			if before-target > 10_000_000 {
				f.late++
			}
			if f.events%128 == 0 {
				f.lags = append(f.lags, float64(max(0, before-target))/1000)
			}
		}
		f.Unlock()
		sent += count
		if f.fault == "disconnect" {
			connection, _, err := http.NewResponseController(w).Hijack()
			if err == nil {
				_ = connection.Close()
			}
			return
		}
		if f.fault == "stream" {
			_ = write(w, []byte("data: {\"error\":{\"message\":\"fixture\"}}\n\n"))
			return
		}
	}
	value, _ := json.Marshal(map[string]any{"choices": []any{}, "usage": usage})
	if write(w, append(append([]byte("data: "), value...), '\n', '\n')) != nil {
		return
	}
	if f.framing == "split" {
		if write(w, []byte("data: [DO")) != nil {
			return
		}
		_ = write(w, []byte("NE]\n\n"))
	} else {
		_ = write(w, []byte("data: [DONE]\n\n"))
	}
}

func main() {
	f := &fixture{}
	flag.IntVar(&f.chunks, "chunks", 64, "output events")
	flag.Float64Var(&f.rate, "rate", 20, "events per second")
	flag.StringVar(&f.framing, "framing", "normal", "SSE framing")
	flag.StringVar(&f.fault, "fault", "none", "injected failure")
	flag.StringVar(&f.mode, "mode", "inference", "inference or otlp")
	flag.Parse()
	if f.chunks <= 0 || f.rate <= 0 || (f.mode != "inference" && f.mode != "otlp") {
		panic("invalid fixture settings")
	}
	mux := http.NewServeMux()
	done := make(chan struct{})
	var once sync.Once
	mux.HandleFunc("POST /control/start", f.begin)
	mux.HandleFunc("GET /control/stats", f.snapshot)
	mux.HandleFunc("POST /control/stop", func(w http.ResponseWriter, r *http.Request) { once.Do(func() { close(done) }) })
	if f.mode == "inference" {
		mux.HandleFunc("POST /v1/chat/completions", f.complete)
	} else {
		mux.HandleFunc("POST /v1/traces", f.receiveOTLP)
		mux.HandleFunc("GET /control/otlp", f.otlpCapture)
	}
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		panic(err)
	}
	server := &http.Server{Handler: mux, ErrorLog: log.New(io.Discard, "", 0)}
	go func() { _ = server.Serve(listener) }()
	fmt.Printf("http://%s\n", listener.Addr())
	<-done
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_ = server.Shutdown(ctx)
}
