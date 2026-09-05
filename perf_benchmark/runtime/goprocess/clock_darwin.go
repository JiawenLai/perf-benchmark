package goprocess

import "golang.org/x/sys/unix"

// CLOCK_UPTIME_RAW is mach_absolute_time in nanoseconds, also used by CPython.
func Now() int64 {
	var value unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_UPTIME_RAW, &value); err != nil {
		panic(err)
	}
	return value.Nano()
}
