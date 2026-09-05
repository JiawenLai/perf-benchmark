package goprocess

import (
	"io"
	"strings"
	"testing"
)

func TestSSEFramingAcrossEveryBoundary(t *testing.T) {
	input := "\ufeff: comment\r\ndata: first\r\ndata: second\r\n\r\ndata: third\r\rdata: ignored\n"
	for split := 0; split <= len(input); split++ {
		reader := io.MultiReader(strings.NewReader(input[:split]), strings.NewReader(input[split:]))
		var values []string
		for value, err := range ReadSSE(reader) {
			if err != nil {
				t.Fatal(split, err)
			}
			values = append(values, value)
		}
		if strings.Join(values, "|") != "first\nsecond|third" {
			t.Fatalf("split=%d values=%q", split, values)
		}
	}
}
func TestSSESizeIsIndependentOfSeparatorsAndIncludesPartialTail(t *testing.T) {
	for _, separator := range []string{"\n", "\r", "\r\n"} {
		for _, extra := range []string{"", "x"} {
			input := ": " + strings.Repeat("x", 1024*1024-7) + separator + "data:" + extra + separator + separator
			var failure error
			for _, err := range ReadSSE(strings.NewReader(input)) {
				failure = err
			}
			if (failure != nil) != (extra != "") {
				t.Fatal(len(input), separator, extra, failure)
			}
		}
	}
	input := strings.Repeat(":x\n", 512*1024) + "x"
	var failure error
	for _, err := range ReadSSE(strings.NewReader(input)) {
		failure = err
	}
	if failure == nil {
		t.Fatal("partial tail escaped event limit")
	}
}
