package main

import (
	"context"
	"fmt"
	"os"
	host "perf-benchmark/runtime/goprocess"
)

func main() {
	http := host.NewHTTP()
	defer http.Close()
	if err := host.Serve(func(ctx context.Context, command host.Command, body []byte) host.Outcome {
		return http.Execute(ctx, command, body, &decoder{count: command.Expectations["count"], dimensions: command.Expectations["dimensions"], usage: map[string]int64{}})
	}, http.CloseSession); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
