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
	if err := host.Serve(func(ctx context.Context, request host.Command, body []byte) host.Outcome {
		return http.Execute(ctx, request, body, newDecoder(request))
	}, http.CloseSession); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
