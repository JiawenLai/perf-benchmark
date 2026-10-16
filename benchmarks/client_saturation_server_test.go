package main

import (
	"bytes"
	"encoding/json"
	"net/http/httptest"
	"testing"
)

func TestOTLPCaptureRetainsIndependentWireBytes(t *testing.T) {
	f := &fixture{mode: "otlp"}
	body := []byte("independent wire evidence")
	request := httptest.NewRequest("POST", "/v1/traces", bytes.NewReader(body))
	request.Header.Set("Content-Type", "application/x-protobuf")
	request.Header.Set("Content-Encoding", "gzip")
	response := httptest.NewRecorder()
	f.receiveOTLP(response, request)
	if response.Code != 200 || f.requests != 1 || f.otlpBytes != int64(len(body)) || len(f.otlpBodies) != 1 {
		t.Fatalf("missing capture: %#v", f)
	}
	response = httptest.NewRecorder()
	f.otlpCapture(response, httptest.NewRequest("GET", "/control/otlp", nil))
	var capture struct {
		Bodies []otlpBody `json:"bodies"`
		Bytes  int64      `json:"bytes"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &capture); err != nil {
		t.Fatal(err)
	}
	if len(capture.Bodies) != 1 || !bytes.Equal(capture.Bodies[0].Body, body) || capture.Bodies[0].ContentEncoding != "gzip" || capture.Bytes != int64(len(body)) {
		t.Fatal("capture did not preserve received bytes and encoding")
	}
}

func TestOTLPCaptureLimitsRemainVisible(t *testing.T) {
	for _, f := range []*fixture{
		{otlpBytes: otlpCaptureBytes},
		{otlpBodies: make([]otlpBody, otlpCaptureRequests)},
	} {
		before := len(f.otlpBodies)
		response := httptest.NewRecorder()
		f.receiveOTLP(response, httptest.NewRequest("POST", "/v1/traces", bytes.NewBufferString("new bytes")))
		if response.Code != 200 || f.requests != 1 || f.otlpDropped != 1 || len(f.otlpBodies) != before {
			t.Fatalf("capture limit was silently ignored: %#v", f)
		}
	}
	f := &fixture{}
	response := httptest.NewRecorder()
	f.receiveOTLP(response, httptest.NewRequest("POST", "/v1/traces", bytes.NewReader(make([]byte, (16<<20)+1))))
	if response.Code != 400 || f.otlpReadErrors != 1 || len(f.otlpBodies) != 0 {
		t.Fatal("oversized request was not marked incomplete")
	}
}
