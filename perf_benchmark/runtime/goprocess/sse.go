package goprocess

import (
	"bufio"
	"bytes"
	"fmt"
	"io"
	"strings"
)

// ReadSSE preserves the existing measurement contract: only a blank line dispatches
// data; EOF discards a partial event. The bound counts field/comment bytes, not
// line separators. go-sse v0.11 dispatches at EOF and counts separators, so its
// reader cannot implement these invariants. Scanner supplies bounded buffering.
func ReadSSE(reader io.Reader) func(func(string, error) bool) {
	return func(yield func(string, error) bool) {
		const limit = 1024 * 1024
		scanner := bufio.NewScanner(reader)
		scanner.Buffer(make([]byte, 4096), limit+3)
		afterCR := false
		size := 0
		scanner.Split(func(data []byte, atEOF bool) (int, []byte, error) {
			offset := 0
			if afterCR && len(data) > 0 {
				afterCR = false
				if data[0] == '\n' {
					offset = 1
				}
			}
			if index := bytes.IndexAny(data[offset:], "\r\n"); index >= 0 {
				index += offset
				afterCR = data[index] == '\r'
				return index + 1, data[offset:index], nil
			}
			if size+len(data)-offset > limit {
				return 0, nil, fmt.Errorf("SSE event exceeds 1 MiB")
			}
			if atEOF {
				return len(data), nil, nil
			}
			return offset, nil, nil
		})
		var fields []string
		first := true
		for scanner.Scan() {
			raw := scanner.Bytes()
			size += len(raw)
			if size > limit {
				yield("", fmt.Errorf("SSE event exceeds 1 MiB"))
				return
			}
			line := string([]rune(string(raw)))
			if first {
				line = strings.TrimPrefix(line, "\ufeff")
				first = false
			}
			if line == "" {
				size = 0
				if len(fields) > 0 {
					event := strings.Join(fields, "\n")
					fields = nil
					if !yield(event, nil) {
						return
					}
				}
			} else if field, value, _ := strings.Cut(line, ":"); field == "data" {
				fields = append(fields, strings.TrimPrefix(value, " "))
			}
		}
		if err := scanner.Err(); err != nil {
			yield("", err)
		}
	}
}
