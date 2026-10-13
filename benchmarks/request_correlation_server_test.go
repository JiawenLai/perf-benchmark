// Diagnostic test binary wrapping the unchanged production reference handler.
// Never use this instrumented binary for performance qualification.
package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"net"
	"net/http"
	"sync"
	"testing"

	"perf-benchmark-fixtures/clock"
)

var correlatedChunks = flag.Int("chunks", 64, "fixture chunks")
var correlatedRate = flag.Float64("rate", 20, "fixture rate")
var correlatedMode = flag.String("mode", "inference", "fixture mode")
var correlatedFraming = flag.String("framing", "normal", "fixture framing")
var correlatedFault = flag.String("fault", "none", "fixture fault")
var enableCorrelation = flag.Bool("correlate", false, "start the intrusive diagnostic server")

type correlatedRow struct {
	ID                 string `json:"id"`
	Entered            int64  `json:"handler_entered_ns"`
	HeaderFlushEnd     int64  `json:"header_flush_end_ns"`
	RoleWriteBegin     int64  `json:"role_write_begin_ns"`
	FirstWriteBegin    int64  `json:"first_write_begin_ns"`
	FirstWriteFlushEnd int64  `json:"first_write_end_ns"`
}

type correlatedWriter struct {
	http.ResponseWriter
	row *correlatedRow
}

func (w *correlatedWriter) Write(value []byte) (int, error) {
	if bytes.Equal(value, emptyEvent) {
		w.row.RoleWriteBegin = clock.Now()
	}
	if w.row.FirstWriteBegin == 0 && bytes.Equal(value, event) {
		w.row.FirstWriteBegin = clock.Now()
	}
	return w.ResponseWriter.Write(value)
}

func (w *correlatedWriter) FlushError() error {
	err := http.NewResponseController(w.ResponseWriter).Flush()
	at := clock.Now()
	if w.row.RoleWriteBegin == 0 {
		w.row.HeaderFlushEnd = at
	} else if w.row.FirstWriteBegin != 0 && w.row.FirstWriteFlushEnd == 0 {
		w.row.FirstWriteFlushEnd = at
	}
	return err
}

func TestCorrelatedReference(t *testing.T) {
	if !*enableCorrelation {
		t.Skip("diagnostic binary requires -correlate")
	}
	if *correlatedMode != "inference" || *correlatedFraming != "normal" || *correlatedFault != "none" {
		t.Fatal("correlation requires normal successful inference")
	}
	f := &fixture{chunks: *correlatedChunks, rate: *correlatedRate, framing: "normal", fault: "none"}
	var mu sync.Mutex
	rows := make([]correlatedRow, 0, 20000)
	dropped := 0
	mux := http.NewServeMux()
	mux.HandleFunc("POST /control/start", f.begin)
	mux.HandleFunc("GET /control/stats", f.snapshot)
	mux.HandleFunc("GET /control/correlation-clock", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]int64{"at_ns": clock.Now()})
	})
	mux.HandleFunc("GET /control/correlation", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		mu.Lock()
		copyRows := append([]correlatedRow{}, rows...)
		lost := dropped
		mu.Unlock()
		_ = json.NewEncoder(w).Encode(map[string]any{"rows": copyRows, "dropped": lost,
			"first_delay_ns": int64(1e9 / f.rate)})
	})
	mux.HandleFunc("POST /v1/chat/completions", func(w http.ResponseWriter, r *http.Request) {
		row := correlatedRow{Entered: clock.Now(), ID: r.Header.Get("X-Benchmark-Diagnostic-Id")}
		f.complete(&correlatedWriter{ResponseWriter: w, row: &row}, r)
		mu.Lock()
		if len(rows) < cap(rows) {
			rows = append(rows, row)
		} else {
			dropped++
		}
		mu.Unlock()
	})
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := &http.Server{Handler: mux}
	defer server.Close()
	fmt.Println("http://" + listener.Addr().String())
	if err := server.Serve(listener); err != http.ErrServerClosed {
		t.Fatal(err)
	}
}
