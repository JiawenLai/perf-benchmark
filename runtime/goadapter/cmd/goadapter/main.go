package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	"perf-benchmark/runtime/goadapter"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := goadapter.ServeJSONL(ctx, os.Stdin, os.Stdout); err != nil {
		_, _ = fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
