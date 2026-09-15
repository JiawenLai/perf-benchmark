package main

import (
	"encoding/json"
	"fmt"
	"math"
	host "perf-benchmark/runtime/goprocess"
)

type decoder struct {
	count, dimensions int
	done              bool
	usage             map[string]int64
}

func (d *decoder) Feed(data []byte, stream bool) (int64, bool, error) {
	if stream {
		return 0, false, fmt.Errorf("embeddings cannot stream")
	}
	var value struct {
		Data []struct {
			Index     *int       `json:"index"`
			Embedding []*float64 `json:"embedding"`
		} `json:"data"`
		Usage map[string]*int64 `json:"usage"`
		Error json.RawMessage   `json:"error"`
	}
	if err := json.Unmarshal(data, &value); err != nil {
		return 0, false, err
	}
	if value.Error != nil || d.count <= 0 || len(value.Data) != d.count {
		return 0, false, fmt.Errorf("invalid embedding count or protocol error")
	}
	seen := make([]bool, d.count)
	dimensions := d.dimensions
	for _, row := range value.Data {
		if row.Index == nil || *row.Index < 0 || *row.Index >= d.count || seen[*row.Index] {
			return 0, false, fmt.Errorf("invalid embedding index")
		}
		seen[*row.Index] = true
		if dimensions == 0 {
			dimensions = len(row.Embedding)
		}
		if dimensions == 0 || len(row.Embedding) != dimensions {
			return 0, false, fmt.Errorf("invalid embedding dimensions")
		}
		for _, coordinate := range row.Embedding {
			if coordinate == nil || math.IsNaN(*coordinate) || math.IsInf(*coordinate, 0) {
				return 0, false, fmt.Errorf("invalid embedding coordinate")
			}
		}
	}
	for _, key := range []string{"prompt_tokens", "total_tokens"} {
		if n := value.Usage[key]; n != nil {
			if *n < 0 {
				return 0, false, fmt.Errorf("invalid usage")
			}
			d.usage[key] = *n
		}
	}
	d.done = true
	return 0, true, nil
}

func (d *decoder) Finish(status string) (host.Content, error) {
	result := host.Content{Kind: "non_text", Usage: d.usage, Valid: true}
	if status == "succeeded" && !d.done {
		return result, host.IncompleteResponse{}
	}
	return result, nil
}
