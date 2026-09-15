package main

import (
	"encoding/json"
	"fmt"
	host "perf-benchmark/runtime/goprocess"
	"unicode/utf8"
)

type item struct {
	Type    string `json:"type"`
	Content []struct {
		Type string `json:"type"`
		Text string `json:"text"`
	} `json:"content"`
}
type response struct {
	Status string `json:"status"`
	Output []item `json:"output"`
	Usage  struct {
		Input   *int64 `json:"input_tokens"`
		Output  *int64 `json:"output_tokens"`
		Total   *int64 `json:"total_tokens"`
		Details struct {
			Cached *int64 `json:"cached_tokens"`
		} `json:"input_tokens_details"`
	} `json:"usage"`
}
type decoder struct {
	stream, done, text, tools bool
	chars                     int64
	finish                    string
	usage                     map[string]int64
}

func (d *decoder) finishResponse(value response, streaming bool) error {
	d.finish = value.Status
	for key, n := range map[string]*int64{"prompt_tokens": value.Usage.Input, "completion_tokens": value.Usage.Output,
		"total_tokens": value.Usage.Total, "cached_tokens": value.Usage.Details.Cached} {
		if n != nil {
			if *n < 0 {
				return fmt.Errorf("invalid Responses usage")
			}
			d.usage[key] = *n
		}
	}
	for _, output := range value.Output {
		switch output.Type {
		case "message":
			for _, part := range output.Content {
				if part.Type == "output_text" {
					if part.Text != "" {
						d.text = true
					}
					if !streaming {
						d.chars += int64(utf8.RuneCountInString(part.Text))
					}
				} else if part.Type != "refusal" {
					return fmt.Errorf("unsupported Responses content")
				}
			}
		case "function_call":
			d.tools = true
		case "reasoning":
		default:
			return fmt.Errorf("unsupported Responses output type")
		}
	}
	d.done = true
	if value.Status != "completed" {
		return host.IncompleteResponse{}
	}
	return nil
}

func (d *decoder) Feed(data []byte, streaming bool) (int64, bool, error) {
	if !utf8.Valid(data) {
		return 0, false, fmt.Errorf("invalid UTF-8")
	}
	if !streaming {
		var value response
		if err := json.Unmarshal(data, &value); err != nil {
			return 0, false, err
		}
		err := d.finishResponse(value, false)
		return 0, err == nil, err
	}
	var event struct {
		Type     string   `json:"type"`
		Delta    *string  `json:"delta"`
		Response response `json:"response"`
	}
	if err := json.Unmarshal(data, &event); err != nil {
		return 0, false, err
	}
	switch event.Type {
	case "response.output_text.delta":
		if event.Delta == nil {
			return 0, false, fmt.Errorf("missing text delta")
		}
		chars := int64(utf8.RuneCountInString(*event.Delta))
		d.chars += chars
		d.text = d.text || chars > 0
		return chars, false, nil
	case "response.completed", "response.failed", "response.incomplete":
		if event.Type != "response."+event.Response.Status {
			return 0, false, fmt.Errorf("inconsistent Responses terminal status")
		}
		err := d.finishResponse(event.Response, true)
		return 0, err == nil, err
	case "response.function_call_arguments.delta":
		if event.Delta == nil {
			return 0, false, fmt.Errorf("missing tool arguments delta")
		}
		d.tools = true
		return 0, false, nil
	case "error":
		return 0, false, fmt.Errorf("upstream Responses error")
	case "response.created", "response.queued", "response.in_progress", "response.output_item.added",
		"response.output_item.done", "response.content_part.added", "response.content_part.done",
		"response.output_text.done", "response.function_call_arguments.done",
		"response.refusal.delta", "response.refusal.done", "response.reasoning_summary_part.added",
		"response.reasoning_summary_part.done", "response.reasoning_summary_text.delta", "response.reasoning_summary_text.done",
		"response.reasoning_text.delta", "response.reasoning_text.done":
		return 0, false, nil
	default:
		return 0, false, fmt.Errorf("unsupported Responses event: %s", event.Type)
	}
}

func (d *decoder) Finish(status string) (host.Content, error) {
	kind := "non_text"
	if d.text && !d.tools {
		kind = "text"
	}
	result := host.Content{Kind: kind, Chars: d.chars, Usage: d.usage, FinishReason: d.finish, Valid: true}
	if status == "succeeded" && !d.done {
		return result, host.IncompleteResponse{}
	}
	return result, nil
}
