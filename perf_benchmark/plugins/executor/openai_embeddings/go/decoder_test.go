package main

import "testing"

func TestVectorsRejectInvalidStructure(t *testing.T) {
	for _, body := range []string{
		`{"data":[{"index":0,"embedding":[0.1]},{"index":0,"embedding":[0.2]}]}`,
		`{"data":[{"index":0,"embedding":[0.1]},{"index":1,"embedding":[0.2,0.3]}]}`,
		`{"data":[{"index":0,"embedding":[null]},{"index":1,"embedding":[0.2]}]}`,
		`{"data":[{"index":0,"embedding":[1e400]},{"index":1,"embedding":[0.2]}]}`,
		`{"data":[]}`, `{"error":{}}`, `null`,
	} {
		d := &decoder{count: 2, usage: map[string]int64{}}
		if _, _, err := d.Feed([]byte(body), false); err == nil {
			t.Fatalf("accepted %s", body)
		}
	}
}

func TestMissingUsageAndCancellationAreNotZeroCounts(t *testing.T) {
	d := &decoder{count: 1, dimensions: 2, usage: map[string]int64{}}
	if _, _, err := d.Feed([]byte(`{"data":[{"index":0,"embedding":[0.1,0.2]}]}`), false); err != nil {
		t.Fatal(err)
	}
	value, err := d.Finish("succeeded")
	if err != nil || len(value.Usage) != 0 || value.Kind != "non_text" {
		t.Fatal(value, err)
	}
	d = &decoder{count: 1, usage: map[string]int64{}}
	if _, err := d.Finish("cancelled"); err != nil {
		t.Fatal(err)
	}
	if _, err := d.Finish("succeeded"); err == nil {
		t.Fatal("accepted incomplete response")
	}
}
