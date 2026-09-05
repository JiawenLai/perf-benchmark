package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"sort"
	"strings"
	"unicode/utf8"

	host "perf-benchmark/runtime/goprocess"
)

type chatDecoder struct {
	retain          bool
	stream          bool
	done            bool
	chars           int64
	usage           map[string]int64
	text, reasoning strings.Builder
	tools           map[int64]map[string]any
	function        map[string]string
	finish          string
}

func newDecoder(command host.Command) *chatDecoder {
	return &chatDecoder{retain: command.Retain, stream: command.Stream, usage: map[string]int64{}, tools: map[int64]map[string]any{}, function: map[string]string{"name": "", "arguments": ""}}
}
func object(value any) map[string]any { v, _ := value.(map[string]any); return v }
func array(value any) []any           { v, _ := value.([]any); return v }
func text(value any) string           { v, _ := value.(string); return v }
func integer(value any) (int64, bool) {
	number, ok := value.(json.Number)
	if !ok {
		return 0, false
	}
	n, err := number.Int64()
	return n, err == nil
}
func count(value string) int64 { return int64(utf8.RuneCountInString(value)) }
func (d *chatDecoder) recordUsage(value any) {
	usage := object(value)
	for _, key := range []string{"prompt_tokens", "completion_tokens", "total_tokens"} {
		if n, ok := integer(usage[key]); ok && n >= 0 {
			d.usage[key] = n
		}
	}
	if n, ok := integer(object(usage["prompt_tokens_details"])["cached_tokens"]); ok {
		d.usage["cached_tokens"] = n
	}
}
func (d *chatDecoder) finishReason(value any) {
	switch text(value) {
	case "stop", "length", "tool_calls", "function_call", "content_filter":
		d.finish = text(value)
	default:
		d.finish = ""
	}
}
func (d *chatDecoder) Feed(data []byte, streaming bool) (int64, bool, error) {
	if !utf8.Valid(data) {
		return 0, false, fmt.Errorf("invalid UTF-8")
	}
	if streaming && string(data) == "[DONE]" {
		d.done = true
		return 0, true, nil
	}
	var value map[string]any
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	if err := decoder.Decode(&value); err != nil || value == nil {
		return 0, false, fmt.Errorf("invalid OpenAI JSON object")
	}
	var trailing any
	if decoder.Decode(&trailing) != io.EOF {
		return 0, false, fmt.Errorf("invalid trailing JSON data")
	}
	if _, exists := value["error"]; exists {
		return 0, false, fmt.Errorf("upstream protocol error")
	}
	d.recordUsage(value["usage"])
	choices := array(value["choices"])
	if !streaming {
		if len(choices) == 0 {
			return 0, false, fmt.Errorf("JSON response has no choices")
		}
		choice := object(choices[0])
		message := object(choice["message"])
		if message == nil {
			return 0, false, fmt.Errorf("JSON response has no message")
		}
		d.finishReason(choice["finish_reason"])
		thought, exists := message["reasoning_content"]
		if !exists {
			thought = message["reasoning"]
		}
		d.chars += count(text(message["content"])) + count(text(thought))
		if d.retain {
			d.text.WriteString(text(message["content"]))
			d.reasoning.WriteString(text(thought))
		}
		d.chars += d.toolChars(message, false)
		d.done = true
		return 0, true, nil
	}
	var chars int64
	for _, raw := range choices {
		choice := object(raw)
		if _, ok := choice["finish_reason"].(string); ok {
			d.finishReason(choice["finish_reason"])
		}
		delta := object(choice["delta"])
		content, thought := text(delta["content"]), text(delta["reasoning_content"])
		if thought == "" {
			thought = text(delta["reasoning"])
		}
		chars += count(content) + count(thought) + d.toolChars(delta, true)
		if d.retain {
			d.text.WriteString(content)
			d.reasoning.WriteString(thought)
		}
	}
	d.chars += chars
	return chars, false, nil
}
func (d *chatDecoder) toolChars(delta map[string]any, streaming bool) int64 {
	var chars int64
	for position, item := range array(delta["tool_calls"]) {
		raw := object(item)
		if raw == nil {
			continue
		}
		function := object(raw["function"])
		name, arguments := text(function["name"]), text(function["arguments"])
		chars += count(name) + count(arguments)
		if !d.retain {
			continue
		}
		if !streaming {
			d.tools[int64(position)] = raw
			continue
		}
		index, _ := integer(raw["index"])
		current := d.tools[index]
		if current == nil {
			current = map[string]any{"id": "", "type": "function", "function": map[string]any{"name": "", "arguments": ""}}
			d.tools[index] = current
		}
		for _, key := range []string{"id", "type"} {
			if value := text(raw[key]); value != "" {
				current[key] = value
			}
		}
		target := object(current["function"])
		target["name"], target["arguments"] = text(target["name"])+name, text(target["arguments"])+arguments
	}
	for _, key := range []string{"name", "arguments"} {
		value := text(object(delta["function_call"])[key])
		chars += count(value)
		if d.retain {
			if streaming {
				d.function[key] += value
			} else {
				d.function[key] = value
			}
		}
	}
	return chars
}
func (d *chatDecoder) Finish(status string) (host.Content, error) {
	result := host.Content{Chars: d.chars, Usage: d.usage, FinishReason: d.finish, Valid: true}
	var err error
	if status == "succeeded" && !d.done {
		err = host.IncompleteResponse{}
	}
	if status == "succeeded" && d.stream && d.chars == 0 && err == nil {
		err = fmt.Errorf("stream completed without output chunks")
	}
	if err != nil {
		status = "failed"
	}
	hasTool := len(d.tools) > 0 || d.function["name"] != "" || d.function["arguments"] != ""
	result.Valid = !(status != "succeeded" && hasTool && d.finish != "tool_calls" && d.finish != "function_call")
	if d.retain && status != "failed" && result.Valid {
		message := map[string]any{"role": "assistant", "content": d.text.String()}
		if d.reasoning.Len() > 0 {
			message["reasoning_content"] = d.reasoning.String()
		}
		if len(d.tools) > 0 {
			keys := make([]int64, 0, len(d.tools))
			for key := range d.tools {
				keys = append(keys, key)
			}
			sort.Slice(keys, func(i, j int) bool { return keys[i] < keys[j] })
			tools := make([]map[string]any, 0, len(keys))
			for _, key := range keys {
				tools = append(tools, d.tools[key])
			}
			message["tool_calls"] = tools
		}
		if d.function["name"] != "" || d.function["arguments"] != "" {
			message["function_call"] = d.function
		}
		buffer := bytes.Buffer{}
		encoder := json.NewEncoder(&buffer)
		encoder.SetEscapeHTML(false)
		if encodeErr := encoder.Encode(message); encodeErr != nil {
			return result, encodeErr
		}
		result.Continuation = bytes.TrimSuffix(buffer.Bytes(), []byte{'\n'})
	}
	return result, err
}
