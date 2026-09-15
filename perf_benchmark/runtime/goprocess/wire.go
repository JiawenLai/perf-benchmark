// Package goprocess owns the local process protocol and request resource lifetime.
package goprocess

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"strconv"
	"sync"
)

type Command struct {
	Expectations    map[string]int    `json:"expectations"`
	NotifyStart     bool              `json:"notify_start"`
	Started         func(int64)       `json:"-"`
	SessionID       string            `json:"session_id"`
	ConnectionScope string            `json:"connection_scope"`
	VerifySSL       bool              `json:"verify_ssl"`
	ID              uint64            `json:"id"`
	Kind            string            `json:"kind"`
	BodyLength      int64             `json:"body_length"`
	URL             string            `json:"url"`
	Method          string            `json:"method"`
	Headers         map[string]string `json:"headers"`
	Stream          bool              `json:"stream"`
	Retain          bool              `json:"retain"`
	Timeout         float64           `json:"timeout"`
	Plan            Plan              `json:"plan"`
}

type Plan struct {
	AfterOutputs       *int64   `json:"after_outputs"`
	AfterFirstOutputMS *float64 `json:"after_first_output_ms"`
	Action             string   `json:"action"`
}

type Outcome struct {
	OutputKind        string           `json:"output_kind"`
	ID                uint64           `json:"id"`
	Kind              string           `json:"kind"`
	NowNS             int64            `json:"now_ns,omitempty"`
	StartedNS         *int64           `json:"started_ns"`
	CompletedNS       *int64           `json:"completed_ns"`
	HTTPStatus        *int             `json:"http_status"`
	Status            string           `json:"status"`
	Error             string           `json:"error,omitempty"`
	Origin            string           `json:"error_origin,omitempty"`
	Retryable         bool             `json:"retryable"`
	Samples           [][3]int64       `json:"samples"`
	OutputChars       int64            `json:"output_chars"`
	Usage             map[string]int64 `json:"usage"`
	FinishReason      string           `json:"finish_reason,omitempty"`
	Continuation      json.RawMessage  `json:"continuation"`
	ContinuationValid bool             `json:"continuation_valid"`
	TriggerNS         *int64           `json:"trigger_ns"`
	DecisionNS        *int64           `json:"decision_ns"`
	AppliedNS         *int64           `json:"applied_ns"`
}

func ReadFrame(reader io.Reader, value any) error {
	var size uint32
	if err := binary.Read(reader, binary.BigEndian, &size); err != nil {
		return err
	}
	if size > 1024*1024 {
		return fmt.Errorf("control frame exceeds 1 MiB")
	}
	data := make([]byte, size)
	if _, err := io.ReadFull(reader, data); err != nil {
		return err
	}
	return json.Unmarshal(data, value)
}

// Serve accepts bodies separately from control, so a blocked upload cannot block cancellation.
// The Python admission window owns the number of outstanding request commands.
func Serve(execute func(context.Context, Command, []byte) Outcome, closeSession func(string)) error {
	fd, err := strconv.Atoi(os.Args[1])
	if err != nil {
		return err
	}
	file := os.NewFile(uintptr(fd), "control")
	control, err := net.FileConn(file)
	file.Close()
	if err != nil {
		return err
	}
	ctx, stop := context.WithCancel(context.Background())
	defer stop()
	var lock, outputLock sync.Mutex
	cancellations := map[uint64]context.CancelFunc{}
	cancelledBeforeBody := map[uint64]bool{}
	var lastReceived uint64
	var workers sync.WaitGroup
	send := func(value Outcome) {
		data, err := json.Marshal(value)
		if err != nil {
			panic(err)
		}
		outputLock.Lock()
		defer outputLock.Unlock()
		if err = binary.Write(os.Stdout, binary.BigEndian, uint32(len(data))); err == nil {
			_, err = os.Stdout.Write(data)
		}
		if err != nil {
			stop()
		}
	}
	controlDone := make(chan struct{})
	go func() {
		defer close(controlDone)
		for {
			var command Command
			if err := ReadFrame(control, &command); err != nil {
				stop()
				return
			}
			switch command.Kind {
			case "cancel":
				lock.Lock()
				if cancel := cancellations[command.ID]; cancel != nil {
					cancel()
				} else if command.ID > lastReceived {
					cancelledBeforeBody[command.ID] = true
				}
				lock.Unlock()
			case "shutdown":
				stop()
				return
			default:
				stop()
				return
			}
		}
	}()
	defer func() { stop(); workers.Wait(); control.Close(); <-controlDone }()
	for {
		var command Command
		if err := ReadFrame(os.Stdin, &command); err != nil {
			if err == io.EOF {
				return nil
			}
			return err
		}
		if command.Kind == "hello" {
			send(Outcome{ID: command.ID, Kind: "hello", NowNS: Now()})
			continue
		}
		if command.Kind == "close_session" {
			closeSession(command.SessionID)
			send(Outcome{ID: command.ID, Kind: "closed"})
			continue
		}
		if command.Kind != "request" || command.BodyLength < 0 {
			return fmt.Errorf("invalid request command")
		}
		requestContext, cancel := context.WithCancel(ctx)
		lock.Lock()
		if cancelledBeforeBody[command.ID] {
			cancel()
			delete(cancelledBeforeBody, command.ID)
		}
		cancellations[command.ID] = cancel
		lastReceived = command.ID
		lock.Unlock()
		body := make([]byte, command.BodyLength)
		if _, err := io.ReadFull(os.Stdin, body); err != nil {
			cancel()
			return err
		}
		workers.Add(1)
		go func() {
			defer workers.Done()
			defer cancel()
			var started chan int64
			var notified chan struct{}
			if command.NotifyStart {
				started, notified = make(chan int64, 1), make(chan struct{})
				command.Started = func(at int64) { started <- at }
				go func() {
					defer close(notified)
					for at := range started {
						send(Outcome{ID: command.ID, Kind: "started", NowNS: at})
					}
				}()
			}
			value := execute(requestContext, command, body)
			if started != nil {
				close(started)
				<-notified
			}
			value.ID, value.Kind = command.ID, "result"
			lock.Lock()
			delete(cancellations, command.ID)
			lock.Unlock()
			send(value)
		}()
	}
}
