package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestStreamOracleAndLedger(t *testing.T) {
	m := &Mock{runs: make(map[string]*RunLedger)}
	s := httptest.NewServer(m)
	defer s.Close()
	r, err := http.Post(s.URL+"/control/runs", "application/json", strings.NewReader(`{"id":"test","ttft_ms":20,"gap_ms":10,"input_tokens":32,"output_tokens":8,"usage_separate":true,"usage_tail_ms":20,"done_tail_ms":20}`))
	if err != nil {
		t.Fatal(err)
	}
	r.Body.Close()
	if r.StatusCode != 201 {
		t.Fatal(r.StatusCode)
	}
	r, err = http.Post(s.URL+"/runs/test/v1/chat/completions", "application/json", strings.NewReader(`{"stream":true,"max_tokens":8,"messages":[{"role":"user","content":"A"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	body, err := io.ReadAll(r.Body)
	r.Body.Close()
	if err != nil {
		t.Fatal(err)
	}
	if strings.Count(string(body), `"content":" A"`) != 8 || strings.Count(string(body), "[DONE]") != 1 {
		t.Fatal(string(body))
	}
	r, err = http.Get(s.URL + "/control/runs/test")
	if err != nil {
		t.Fatal(err)
	}
	defer r.Body.Close()
	var ledger RunLedger
	if err = json.NewDecoder(r.Body).Decode(&ledger); err != nil {
		t.Fatal(err)
	}
	if len(ledger.Records) != 1 {
		t.Fatal(len(ledger.Records))
	}
	rec := ledger.Records[0]
	if rec.Status != 200 || rec.Cancelled || len(rec.ContentMS) != 8 || rec.RequestedTokens != 8 || rec.Prompt != "A" {
		t.Fatalf("%+v", rec)
	}
	if rec.ContentMS[0] < 20 || rec.ContentMS[7] < 90 || rec.LastJSONMS < 110 || rec.DoneMS < 130 {
		t.Fatalf("early sends: %+v", rec)
	}
	if rec.ContentMS[7] >= rec.LastJSONMS || rec.LastJSONMS >= rec.DoneMS {
		t.Fatalf("wrong boundaries: %+v", rec)
	}
}

func TestFailureCountExcludesProbe(t *testing.T) {
	m := &Mock{runs: map[string]*RunLedger{"test": {Profile: Profile{ID: "test", InputTokens: 32, OutputTokens: 8, FirstChunkTokens: 1, ProbeRequests: 1, FailEvery: 2}}}}
	for i, status := range []int{200, 200, 500, 200, 500} {
		r := httptest.NewRequest("POST", "/runs/test/v1/chat/completions", strings.NewReader(`{"stream":false,"max_tokens":8,"prompt":"A"}`))
		w := httptest.NewRecorder()
		m.ServeHTTP(w, r)
		if w.Code != status {
			t.Fatalf("ordinal %d: %d", i+1, w.Code)
		}
	}
	if !m.runs["test"].Records[0].Probe || m.runs["test"].Records[1].Probe {
		t.Fatal("probe classification")
	}
}

func TestProfileRejectsDuplicateAndInvalid(t *testing.T) {
	m := &Mock{runs: make(map[string]*RunLedger)}
	for _, pair := range []struct {
		body   string
		status int
	}{
		{`{"id":"bad","input_tokens":32,"output_tokens":1}`, 400},
		{`{"id":"ok","input_tokens":32,"output_tokens":8}`, 201},
		{`{"id":"ok","input_tokens":32,"output_tokens":8}`, 409},
	} {
		w := httptest.NewRecorder()
		m.ServeHTTP(w, httptest.NewRequest("POST", "/control/runs", strings.NewReader(pair.body)))
		if w.Code != pair.status {
			t.Fatal(w.Code, pair.body)
		}
	}
}

func TestOpenAITextParts(t *testing.T) {
	m := &Mock{runs: map[string]*RunLedger{"text": {Profile: Profile{ID: "text", InputTokens: 32, OutputTokens: 8, FirstChunkTokens: 1}}}}
	w := httptest.NewRecorder()
	m.ServeHTTP(w, httptest.NewRequest("POST", "/runs/text/v1/chat/completions", strings.NewReader(`{"max_completion_tokens":8,"messages":[{"role":"user","content":[{"type":"text","text":"A A"}]}]}`)))
	if w.Code != 200 || m.runs["text"].Records[0].Prompt != "A A" || m.runs["text"].Records[0].RequestedTokens != 8 {
		t.Fatal(w.Code, m.runs["text"].Records)
	}
}
