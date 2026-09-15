package main

import "testing"

func TestRankingsRejectInvalidStructure(t *testing.T) {
	for _, body := range []string{
		`{"results":[{"index":0,"relevance_score":0.8},{"index":0,"relevance_score":0.2}]}`,
		`{"results":[{"index":0,"relevance_score":0.1},{"index":1,"relevance_score":0.2}]}`,
		`{"results":[{"index":0,"relevance_score":null},{"index":1,"relevance_score":0.2}]}`,
		`{"results":[{"index":2,"relevance_score":0.8},{"index":1,"relevance_score":0.2}]}`,
		`{"results":[]}`, `{"error":{}}`, `null`,
	} {
		d := &decoder{count: 2, topN: 2}
		if _, _, err := d.Feed([]byte(body), false); err == nil {
			t.Fatalf("accepted %s", body)
		}
	}
}

func TestRankingCancellationRetainsNonTextSemantics(t *testing.T) {
	d := &decoder{count: 1, topN: 1}
	value, err := d.Finish("cancelled")
	if err != nil || value.Kind != "non_text" || len(value.Usage) != 0 {
		t.Fatal(value, err)
	}
	if _, err = d.Finish("succeeded"); err == nil {
		t.Fatal("accepted incomplete ranking")
	}
}
