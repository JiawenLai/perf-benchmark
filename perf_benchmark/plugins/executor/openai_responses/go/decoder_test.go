package main

import "testing"

func TestResponsesPartialAndMixedOutputs(t *testing.T) {
	d := &decoder{stream: true, usage: map[string]int64{}}
	if chars, _, err := d.Feed([]byte(`{"type":"response.output_text.delta","delta":"hello"}`), true); err != nil || chars != 5 {
		t.Fatal(chars, err)
	}
	value, err := d.Finish("cancelled")
	if err != nil || value.Chars != 5 || len(value.Usage) != 0 {
		t.Fatal(value, err)
	}
	if chars, _, err := d.Feed([]byte(`{"type":"response.function_call_arguments.delta","delta":"{}"}`), true); err != nil || chars != 0 {
		t.Fatal(chars, err)
	}
	d.Feed([]byte(`{"type":"response.completed","response":{"status":"completed","output":[{"type":"function_call"}],"usage":{"output_tokens":10}}}`), true)
	value, err = d.Finish("succeeded")
	if err != nil || value.Kind != "non_text" || value.Chars != 5 || value.Usage["completion_tokens"] != 10 {
		t.Fatal(value, err)
	}
}

func TestResponsesRejectsMalformedTerminalAndUsage(t *testing.T) {
	for _, body := range []string{
		`{"type":"response.failed","response":{"status":"completed"}}`,
		`{"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":-1}}}`,
		`{"type":"response.output_text.delta"}`, `{"type":"unknown"}`, `null`,
	} {
		d := &decoder{stream: true, usage: map[string]int64{}}
		if _, _, err := d.Feed([]byte(body), true); err == nil {
			t.Fatalf("accepted %s", body)
		}
	}
}
