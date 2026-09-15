package main

import "testing"

func TestCompletionProtocol(t *testing.T) {
	for _, body := range []string{`{"error":{}}`, `{"choices":[{"index":1,"text":"x"}]}`, `{"usage":{"completion_tokens":-1}}`, `null`, `{} {}`} {
		d := &decoder{stream: true, usage: map[string]int64{}}
		_, _, err := d.Feed([]byte(body), true)
		if err == nil {
			_, err = d.Finish("succeeded")
		}
		if err == nil {
			t.Fatalf("accepted malformed response %s", body)
		}
	}
	d := &decoder{stream: true, usage: map[string]int64{}}
	_, _, err := d.Feed([]byte(`{"choices":[{"index":0,"text":"x","finish_reason":"length"}]}`), true)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = d.Finish("succeeded"); err == nil {
		t.Fatal("accepted stream without DONE")
	}
	if _, err = d.Finish("cancelled"); err != nil {
		t.Fatal("cancellation lost partial facts")
	}
	d.Feed([]byte("[DONE]"), true)
	content, err := d.Finish("succeeded")
	if err != nil || len(content.Usage) != 0 || content.Chars != 1 {
		t.Fatal(content, err)
	}
}

func TestFixedOutputRequiresReportedAdherence(t *testing.T) {
	for _, usage := range []map[string]int64{{}, {"completion_tokens": 1}} {
		d := &decoder{expected: 2, done: true, seen: true, finish: "length", usage: usage}
		if _, err := d.Finish("succeeded"); err == nil {
			t.Fatal("fixed output silently accepted mismatch or missing usage")
		}
		if _, err := d.Finish("cancelled"); err != nil {
			t.Fatal("partial cancellation must retain facts")
		}
	}
}
