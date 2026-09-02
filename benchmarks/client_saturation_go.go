// Benchmark-only HTTP/SSE worker. Not a production executor or public IPC API.
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"runtime"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unicode/utf8"
)

type command struct {
	ID          int64             `json:"id"`
	Kind        string            `json:"kind"`
	Target      int64             `json:"target"`
	URL         string            `json:"url"`
	Headers     map[string]string `json:"headers"`
	Body        json.RawMessage   `json:"body"`
	Stream      bool              `json:"stream"`
	Retain      bool              `json:"retain"`
	Start       int64             `json:"start"`
	End         int64             `json:"end"`
	Concurrency int               `json:"concurrency"`
}

type output struct {
	ID           int64          `json:"id"`
	Elapsed      int64          `json:"elapsed_ns"`
	Start        int64          `json:"start_ns"`
	Duration     int64          `json:"duration_ns"`
	Status       int            `json:"status"`
	Error        string         `json:"error"`
	Cancelled    bool           `json:"cancelled"`
	Samples      [][3]int64     `json:"samples"`
	Usage        map[string]any `json:"usage"`
	Chars        int64          `json:"chars"`
	Content      string         `json:"content"`
	WindowEvents int64          `json:"window_events"`
	WindowChars  int64          `json:"window_chars"`
	Reads        int64          `json:"reads"`
	Bytes        int64          `json:"bytes"`
	HTTPNS       int64          `json:"http_ns"`
	CPU          float64        `json:"cpu_seconds"`
	RSS          float64        `json:"rss_high_water_mib"`
	Lag          float64        `json:"loop_lag_p99_ms"`
}

type event struct {
	Choices []struct {
		Delta struct {
			Content string `json:"content"`
		} `json:"delta"`
		Message struct {
			Content string `json:"content"`
		} `json:"message"`
	} `json:"choices"`
	Usage map[string]any  `json:"usage"`
	Error json.RawMessage `json:"error"`
}

var origin = time.Now()
var outputMu sync.Mutex
var cancelMu sync.Mutex
var cancellations = map[int64]context.CancelFunc{}
var windowStart, windowEnd atomic.Int64
var workers sync.WaitGroup
var monitorDone = make(chan struct{})
var measuredCPU, measuredLag float64

func elapsed() int64 { return time.Since(origin).Nanoseconds() }

func send(value output) {
	data, err := json.Marshal(value)
	if err != nil {
		panic(err)
	}
	outputMu.Lock()
	defer outputMu.Unlock()
	if _, err = os.Stdout.Write(append(data, '\n')); err != nil {
		os.Exit(2)
	}
}

func cpuSeconds() float64 {
	var usage syscall.Rusage
	_ = syscall.Getrusage(syscall.RUSAGE_SELF, &usage)
	return float64(usage.Utime.Sec+usage.Stime.Sec) + float64(usage.Utime.Usec+usage.Stime.Usec)/1e6
}

func monitor() {
	time.Sleep(time.Duration(max(0, windowStart.Load()-elapsed())))
	startCPU := cpuSeconds()
	lags := make([]float64, 0, 4096)
	for elapsed() < windowEnd.Load() {
		expected := elapsed() + 10_000_000
		time.Sleep(time.Duration(max(0, min(expected, windowEnd.Load())-elapsed())))
		if elapsed() < windowEnd.Load() {
			lags = append(lags, float64(max(0, elapsed()-expected))/1e6)
		}
	}
	measuredCPU = cpuSeconds() - startCPU
	if len(lags) > 0 {
		sort.Float64s(lags)
		measuredLag = lags[min(len(lags)-1, int(float64(len(lags))*.99))]
	}
	close(monitorDone)
}

// A frame timestamp is the application's Read completion time, before decoding.
func applyEvent(data []byte, at int64, value *output, retain bool, content *strings.Builder) (bool, error) {
	if bytes.Equal(data, []byte("[DONE]")) {
		return true, nil
	}
	if !utf8.Valid(data) {
		return false, errors.New("invalid UTF-8")
	}
	var decoded event
	if err := json.Unmarshal(data, &decoded); err != nil {
		return false, err
	}
	if len(decoded.Error) > 0 && string(decoded.Error) != "null" {
		return false, errors.New("upstream stream error")
	}
	if decoded.Usage != nil {
		value.Usage = decoded.Usage
	}
	var chars int64
	for _, choice := range decoded.Choices {
		chars += int64(utf8.RuneCountInString(choice.Delta.Content))
		if retain {
			content.WriteString(choice.Delta.Content)
		}
	}
	if chars > 0 {
		value.Chars += chars
		value.Samples = append(value.Samples, [3]int64{int64(len(value.Samples) + 1), at - value.Start, chars})
		if windowStart.Load() <= at && at < windowEnd.Load() {
			value.WindowEvents++
			value.WindowChars += chars
		}
	}
	return false, nil
}

func execute(client *http.Client, cmd command, ctx context.Context, cancel context.CancelFunc) {
	defer workers.Done()
	defer cancel()
	defer func() { cancelMu.Lock(); delete(cancellations, cmd.ID); cancelMu.Unlock() }()
	value := output{ID: cmd.ID, Samples: make([][3]int64, 0, 64)}
	var content strings.Builder
	request, err := http.NewRequestWithContext(ctx, "POST", cmd.URL, bytes.NewReader(cmd.Body))
	if err != nil {
		value.Error = err.Error()
		send(value)
		return
	}
	for key, val := range cmd.Headers {
		request.Header.Set(key, val)
	}
	request.Header.Set("Content-Type", "application/json")
	value.Start = elapsed()
	last := value.Start
	defer func() {
		value.Duration = last - value.Start
		value.HTTPNS = max(0, min(last, windowEnd.Load())-max(value.Start, windowStart.Load()))
		value.Content = content.String()
		send(value)
	}()
	response, err := client.Do(request)
	if err != nil {
		last = elapsed()
		value.Error = err.Error()
		value.Cancelled = errors.Is(err, context.Canceled)
		return
	}
	defer response.Body.Close()
	value.Status = response.StatusCode
	if response.StatusCode >= 400 {
		last = elapsed()
		value.Error = fmt.Sprintf("HTTP %d", response.StatusCode)
		return
	}
	buffer := make([]byte, 32*1024)
	tail := make([]byte, 0, 1024)
	dataLines := make([]byte, 0, 1024)
	done := false
	for !done {
		n, readErr := response.Body.Read(buffer)
		at := elapsed()
		if n > 0 {
			last = at
			if windowStart.Load() <= at && at < windowEnd.Load() {
				value.Reads++
				value.Bytes += int64(n)
			}
			tail = append(tail, buffer[:n]...)
			if cmd.Stream {
				for {
					index := bytes.IndexByte(tail, '\n')
					if index < 0 {
						break
					}
					line := bytes.TrimSuffix(tail[:index], []byte{'\r'})
					tail = tail[index+1:]
					if len(line) == 0 && len(dataLines) > 0 {
						done, err = applyEvent(bytes.TrimSuffix(dataLines, []byte{'\n'}), at, &value, cmd.Retain, &content)
						dataLines = dataLines[:0]
						if err != nil {
							value.Error = err.Error()
							return
						}
						if done {
							break
						}
					} else if bytes.HasPrefix(line, []byte("data:")) {
						data := bytes.TrimPrefix(line[5:], []byte{' '})
						dataLines = append(append(dataLines, data...), '\n')
					}
				}
			}
		}
		if readErr != nil {
			if readErr != io.EOF {
				value.Error = readErr.Error()
				value.Cancelled = errors.Is(readErr, context.Canceled)
				return
			}
			if cmd.Stream && !done {
				value.Error = "stream ended before DONE"
				return
			}
			break
		}
	}
	if !cmd.Stream {
		var decoded event
		if !utf8.Valid(tail) {
			value.Error = "invalid UTF-8"
			return
		}
		if err = json.Unmarshal(tail, &decoded); err != nil {
			value.Error = err.Error()
			return
		}
		if len(decoded.Error) > 0 {
			value.Error = "upstream JSON error"
			return
		}
		value.Usage = decoded.Usage
		for _, choice := range decoded.Choices {
			value.Chars += int64(utf8.RuneCountInString(choice.Message.Content))
			if cmd.Retain {
				content.WriteString(choice.Message.Content)
			}
		}
		if windowStart.Load() <= last && last < windowEnd.Load() {
			value.WindowChars = value.Chars
		}
	}
}

func main() {
	transport := &http.Transport{MaxIdleConns: 10000, MaxIdleConnsPerHost: 10000, IdleConnTimeout: 15 * time.Second}
	client := &http.Client{Transport: transport, Timeout: 300 * time.Second}
	decoder := json.NewDecoder(bufio.NewReader(os.Stdin))
	for {
		var cmd command
		if err := decoder.Decode(&cmd); err != nil {
			if err != io.EOF {
				fmt.Fprintln(os.Stderr, err)
			}
			break
		}
		switch cmd.Kind {
		case "hello":
			send(output{ID: cmd.ID, Elapsed: elapsed()})
		case "window":
			windowStart.Store(cmd.Start)
			windowEnd.Store(cmd.End)
			transport.MaxIdleConns = cmd.Concurrency
			transport.MaxIdleConnsPerHost = cmd.Concurrency
			go monitor()
			send(output{ID: cmd.ID})
		case "request":
			ctx, cancel := context.WithCancel(context.Background())
			cancelMu.Lock()
			cancellations[cmd.ID] = cancel
			cancelMu.Unlock()
			workers.Add(1)
			go execute(client, cmd, ctx, cancel)
		case "cancel":
			cancelMu.Lock()
			if cancel := cancellations[cmd.Target]; cancel != nil {
				cancel()
			}
			cancelMu.Unlock()
		case "stats":
			<-monitorDone
			var usage syscall.Rusage
			_ = syscall.Getrusage(syscall.RUSAGE_SELF, &usage)
			scale := 1024.0
			if runtime.GOOS == "darwin" {
				scale = 1024 * 1024
			}
			send(output{ID: cmd.ID, CPU: measuredCPU, RSS: float64(usage.Maxrss) / scale, Lag: measuredLag})
		}
	}
	cancelMu.Lock()
	for _, cancel := range cancellations {
		cancel()
	}
	cancelMu.Unlock()
	workers.Wait()
	transport.CloseIdleConnections()
}
