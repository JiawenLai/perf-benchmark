package goprocess

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"sync"
	"time"
)

type Content struct {
	Chars        int64
	Usage        map[string]int64
	FinishReason string
	Continuation []byte
	Valid        bool
}

type Decoder interface {
	Feed([]byte, bool) (int64, bool, error)
	Finish(string) (Content, error)
}

type IncompleteResponse struct{}

func (IncompleteResponse) Error() string { return "response ended before protocol completion" }

// Reading, raw-byte timestamps and transport cancellation belong to this Host.
// Protocol JSON, output semantics and continuation belong to the supplied Decoder.
type HTTP struct {
	client *http.Client
}

func NewHTTP() *HTTP {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.MaxConnsPerHost = 0
	transport.MaxIdleConns = 0
	transport.MaxIdleConnsPerHost = 10000
	return &HTTP{&http.Client{Transport: transport}}
}
func (h *HTTP) Close() { h.client.CloseIdleConnections() }

type timedReader struct {
	io.Reader
	last int64
	err  error
}

func (r *timedReader) Read(buffer []byte) (int, error) {
	n, err := r.Reader.Read(buffer)
	at := Now()
	if err != nil && err != io.EOF {
		r.err = err
	}
	if n > 0 {
		r.last = at
	}
	return n, err
}

type control struct {
	closed bool
	sync.Mutex
	cancel                     context.CancelFunc
	plan                       Plan
	timer                      *time.Timer
	reason                     string
	origin                     string
	trigger, decision, applied int64
}

func (c *control) stop(reason, origin string, at int64) {
	c.Lock()
	defer c.Unlock()
	if c.closed || c.reason != "" {
		c.cancel()
		return
	}
	c.reason, c.origin, c.trigger = reason, origin, at
	c.decision, c.applied = Now(), Now()
	c.cancel()
}
func (c *control) observe(count, at int64) {
	if c.plan.AfterOutputs != nil && count >= *c.plan.AfterOutputs {
		c.stop("output count reached", "scenario", at)
	} else if count == 1 && c.plan.AfterFirstOutputMS != nil {
		deadline := at + int64(*c.plan.AfterFirstOutputMS*1e6)
		c.Lock()
		if c.reason == "" {
			c.timer = time.AfterFunc(time.Duration(max(0, deadline-Now())), func() { c.stop("output delay reached", "scenario", deadline) })
		}
		c.Unlock()
	}
}

func (h *HTTP) Execute(parent context.Context, cmd Command, body []byte, decoder Decoder) (result Outcome) {
	result.Status, result.ContinuationValid = "succeeded", true
	result.Samples, result.Usage = make([][3]int64, 0, 64), map[string]int64{}
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(cmd.Timeout*float64(time.Second)))
	defer cancel()
	ctrl := &control{cancel: cancel, plan: cmd.Plan}
	stopCallback := context.AfterFunc(parent, func() { ctrl.stop("cancelled", "client", Now()) })
	defer stopCallback()
	if parent.Err() != nil {
		ctrl.stop("cancelled", "client", Now())
	}
	var response *http.Response
	var decodeError error
	defer func() {
		ctrl.Lock()
		ctrl.closed = true
		if ctrl.timer != nil {
			ctrl.timer.Stop()
		}
		if ctrl.reason != "" {
			result.Status, result.Error, result.Origin = "cancelled", ctrl.reason, ctrl.origin
			result.Retryable = false
			if ctrl.origin == "scenario" && cmd.Plan.Action == "fail" {
				result.Status = "failed"
				result.Retryable = true
			}
			result.TriggerNS, result.DecisionNS, result.AppliedNS = &ctrl.trigger, &ctrl.decision, &ctrl.applied
			result.CompletedNS = &ctrl.applied
		}
		ctrl.Unlock()
		content, err := decoder.Finish(result.Status)
		if decodeError == nil {
			decodeError = err
		}
		result.OutputChars, result.Usage = content.Chars, content.Usage
		result.FinishReason, result.Continuation, result.ContinuationValid = content.FinishReason, content.Continuation, content.Valid
		if decodeError != nil && result.Status != "cancelled" {
			result.Status, result.Origin, result.Error = "failed", "protocol", "ProtocolError"
			var incomplete IncompleteResponse
			result.Retryable = errors.As(decodeError, &incomplete)
			if result.Retryable {
				result.Error = "IncompleteResponse"
			}
		}
		if response != nil {
			if result.Status == "succeeded" {
				cleanup := time.AfterFunc(100*time.Millisecond, cancel)
				_, _ = io.CopyN(io.Discard, response.Body, 64<<10)
				cleanup.Stop()
			}
			_ = response.Body.Close()
		}
	}()
	request, err := http.NewRequestWithContext(ctx, cmd.Method, cmd.URL, bytes.NewReader(body))
	if err != nil {
		result.Status, result.Origin, result.Error = "failed", "transport", "InvalidRequest"
		return
	}
	for key, value := range cmd.Headers {
		request.Header.Set(key, value)
	}
	if ctx.Err() != nil {
		end := Now()
		result.CompletedNS = &end
		result.Status, result.Origin, result.Error, result.Retryable = "failed", "transport", "TimeoutError", true
		return
	}
	start := Now()
	result.StartedNS = &start
	response, err = h.client.Do(request)
	if err != nil {
		end := Now()
		result.CompletedNS = &end
		result.Status, result.Origin, result.Error, result.Retryable = "failed", "transport", "TransportError", true
		if errors.Is(err, context.DeadlineExceeded) {
			result.Error = "TimeoutError"
		}
		return
	}
	result.HTTPStatus = &response.StatusCode
	if response.StatusCode >= 400 {
		end := Now()
		result.CompletedNS = &end
		result.Status, result.Origin, result.Error = "failed", "service", fmt.Sprintf("HTTP %d: upstream request rejected", response.StatusCode)
		result.Retryable = response.StatusCode == 429 || response.StatusCode == 502 || response.StatusCode == 503 || response.StatusCode == 504
		return
	}
	reader := &timedReader{Reader: response.Body}
	if cmd.Stream {
		for event, err := range ReadSSE(reader) {
			if err != nil {
				decodeError = err
				break
			}
			if event == "" {
				continue
			}
			chars, done, err := decoder.Feed([]byte(event), true)
			if err != nil {
				decodeError = err
				break
			}
			if chars > 0 {
				count := int64(len(result.Samples) + 1)
				result.Samples = append(result.Samples, [3]int64{count, reader.last, chars})
				ctrl.observe(count, reader.last)
			}
			if done || ctx.Err() != nil {
				break
			}
		}
	} else {
		data, err := io.ReadAll(reader)
		if err == nil {
			_, _, decodeError = decoder.Feed(data, false)
		} else {
			decodeError = err
		}
	}
	if reader.err != nil {
		result.Status, result.Error, result.Origin, result.Retryable = "failed", "TransportError", "transport", true
		decodeError = nil
	}
	end := reader.last
	if end == 0 || reader.err != nil || ctx.Err() != nil {
		end = Now()
	}
	result.CompletedNS = &end
	if ctx.Err() != nil && parent.Err() == nil {
		ctrl.Lock()
		controlled := ctrl.reason != ""
		ctrl.Unlock()
		if !controlled {
			result.Status, result.Error, result.Origin, result.Retryable = "failed", "TimeoutError", "transport", true
			decodeError = nil
		}
	}
	return
}
