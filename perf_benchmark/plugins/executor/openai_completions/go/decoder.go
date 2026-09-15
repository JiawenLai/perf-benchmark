package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	host "perf-benchmark/runtime/goprocess"
	"unicode/utf8"
)

type decoder struct {
	expected           int
	stream, done, seen bool
	chars              int64
	finish             string
	usage              map[string]int64
}

func (d *decoder) Feed(data []byte, streaming bool) (int64, bool, error) {
	if !utf8.Valid(data) {
		return 0, false, fmt.Errorf("invalid UTF-8")
	}
	if streaming && string(data) == "[DONE]" {
		d.done = true
		return 0, true, nil
	}
	var value struct {
		Error   json.RawMessage `json:"error"`
		Choices []struct {
			Index  int     `json:"index"`
			Text   *string `json:"text"`
			Finish *string `json:"finish_reason"`
		} `json:"choices"`
		Usage map[string]json.RawMessage `json:"usage"`
	}
	parser := json.NewDecoder(bytes.NewReader(data))
	if err := parser.Decode(&value); err != nil {
		return 0, false, err
	}
	var extra any
	if parser.Decode(&extra) != io.EOF {
		return 0, false, fmt.Errorf("trailing JSON")
	}
	if value.Error != nil {
		return 0, false, fmt.Errorf("upstream protocol error")
	}
	for _, key := range []string{"prompt_tokens", "completion_tokens", "total_tokens"} {
		if raw, exists := value.Usage[key]; exists {
			if string(raw) == "null" {
				continue
			}
			var count int64
			if err := json.Unmarshal(raw, &count); err != nil || count < 0 {
				return 0, false, fmt.Errorf("invalid usage count")
			}
			d.usage[key] = count
		}
	}
	if raw, exists := value.Usage["prompt_tokens_details"]; exists && string(raw) != "null" {
		var details struct {
			Cached *int64 `json:"cached_tokens"`
		}
		if err := json.Unmarshal(raw, &details); err != nil {
			return 0, false, err
		}
		if details.Cached != nil {
			if *details.Cached < 0 {
				return 0, false, fmt.Errorf("invalid cached count")
			}
			d.usage["cached_tokens"] = *details.Cached
		}
	}
	if len(value.Choices) > 1 || (!streaming && len(value.Choices) != 1) {
		return 0, false, fmt.Errorf("expected a single completion")
	}
	var chars int64
	for _, choice := range value.Choices {
		if choice.Index != 0 || choice.Text == nil {
			return 0, false, fmt.Errorf("invalid completion choice")
		}
		d.seen = true
		chars += int64(utf8.RuneCountInString(*choice.Text))
		if choice.Finish != nil {
			switch *choice.Finish {
			case "stop", "length", "content_filter":
				d.finish = *choice.Finish
			default:
				return 0, false, fmt.Errorf("unknown completion termination")
			}
		}
	}
	d.chars += chars
	if !streaming {
		d.done = true
		return 0, true, nil
	}
	return chars, false, nil
}

func (d *decoder) Finish(status string) (host.Content, error) {
	result := host.Content{Chars: d.chars, Usage: d.usage, FinishReason: d.finish, Valid: true}
	if status == "succeeded" && (!d.done || !d.seen || d.finish == "" || (d.stream && d.chars == 0)) {
		return result, host.IncompleteResponse{}
	}
	if status == "succeeded" && d.expected > 0 {
		count, present := d.usage["completion_tokens"]
		if !present {
			return result, fmt.Errorf("fixed output length unverified: usage missing")
		}
		if count != int64(d.expected) {
			return result, fmt.Errorf("fixed output length not honored")
		}
	}
	return result, nil
}
