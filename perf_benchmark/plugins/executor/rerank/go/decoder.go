package main

import (
	"encoding/json"
	"fmt"
	"math"
	host "perf-benchmark/runtime/goprocess"
)

type decoder struct {
	count, topN int
	done        bool
}

func (d *decoder) Feed(data []byte, stream bool) (int64, bool, error) {
	if stream {
		return 0, false, fmt.Errorf("rerank cannot stream")
	}
	var value struct {
		Results []struct {
			Index *int     `json:"index"`
			Score *float64 `json:"relevance_score"`
		} `json:"results"`
		Error json.RawMessage `json:"error"`
	}
	if err := json.Unmarshal(data, &value); err != nil {
		return 0, false, err
	}
	if value.Error != nil || d.count <= 0 || d.topN <= 0 || len(value.Results) != d.topN {
		return 0, false, fmt.Errorf("invalid ranking count or protocol error")
	}
	seen := make([]bool, d.count)
	previous := math.Inf(1)
	for _, row := range value.Results {
		if row.Index == nil || *row.Index < 0 || *row.Index >= d.count || seen[*row.Index] {
			return 0, false, fmt.Errorf("invalid ranking index")
		}
		if row.Score == nil || math.IsNaN(*row.Score) || math.IsInf(*row.Score, 0) || *row.Score > previous {
			return 0, false, fmt.Errorf("invalid ranking score or order")
		}
		seen[*row.Index], previous = true, *row.Score
	}
	d.done = true
	return 0, true, nil
}

func (d *decoder) Finish(status string) (host.Content, error) {
	result := host.Content{Kind: "non_text", Usage: map[string]int64{}, Valid: true}
	if status == "succeeded" && !d.done {
		return result, host.IncompleteResponse{}
	}
	return result, nil
}
