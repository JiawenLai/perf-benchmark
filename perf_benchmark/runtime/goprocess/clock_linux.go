package goprocess

import "golang.org/x/sys/unix"

// CPython perf_counter_ns uses CLOCK_MONOTONIC on Linux.
func Now() int64 {
	var value unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_MONOTONIC, &value); err != nil {
		panic(err)
	}
	return value.Nano()
}
