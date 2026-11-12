//! Capture-only snapshots must never allocate an additional full response string.
use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

struct Counting;
thread_local! {
    static TRACK: Cell<bool> = const { Cell::new(false) };
    static ALLOCATED: Cell<usize> = const { Cell::new(0) };
}
fn record(bytes: usize) {
    let _ = TRACK.try_with(|track| {
        if track.get() {
            let _ = ALLOCATED.try_with(|count| count.set(count.get() + bytes));
        }
    });
}
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        record(layout.size());
        // SAFETY: forwarding the caller's valid layout to the system allocator.
        unsafe { System.alloc(layout) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        // SAFETY: forwarding the allocation and its unchanged layout.
        unsafe { System.dealloc(ptr, layout) }
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        record(size);
        // SAFETY: forwarding the original allocation and requested size.
        unsafe { System.realloc(ptr, layout, size) }
    }
}
#[global_allocator]
static ALLOCATOR: Counting = Counting;

#[test]
fn disabled_done_snapshots_do_not_allocate_answer_buffers() {
    for kind in ["response.output_text.done", "response.reasoning_text.done"] {
        for text in ["x".repeat(200_000), r"\u4e16".repeat(40_000)] {
            let event = format!(r#"{{"type":"{kind}","text":"{text}"}}"#);
            let mut decoder = perf_openai_responses::create(&perf_rusthttp::Command::default());
            ALLOCATED.with(|count| count.set(0));
            TRACK.with(|track| track.set(true));
            let result = decoder.feed(event.as_bytes(), true);
            TRACK.with(|track| track.set(false));
            assert!(result.is_ok());
            let allocated = ALLOCATED.with(Cell::get);
            assert!(
                allocated < 4096,
                "{kind} allocated {allocated} additional bytes"
            );
            assert!(decoder.take_capture().is_none());
        }
    }
}

#[test]
fn tiny_and_exhausted_capture_budgets_do_not_allocate_full_done_strings() {
    for exhausted in [false, true] {
        for kind in ["response.output_text.done", "response.reasoning_text.done"] {
            let budget = perf_rusthttp::quality::QualityBudget::new(4, 4).unwrap();
            let mut holder = perf_openai_responses::create(&perf_rusthttp::Command::default());
            holder.enable_capture(budget.clone());
            if exhausted {
                holder
                    .feed(
                        br#"{"type":"response.output_text.delta","delta":"hold"}"#,
                        true,
                    )
                    .unwrap();
            }
            let mut decoder = perf_openai_responses::create(&perf_rusthttp::Command::default());
            decoder.enable_capture(budget);
            if exhausted {
                decoder
                    .feed(
                        br#"{"type":"response.output_text.delta","delta":"x"}"#,
                        true,
                    )
                    .unwrap();
            }
            let text = r"\ud83d\ude00".repeat(40_000);
            let event = format!(r#"{{"type":"{kind}","text":"{text}"}}"#);
            ALLOCATED.with(|count| count.set(0));
            TRACK.with(|track| track.set(true));
            let result = decoder.feed(event.as_bytes(), true);
            TRACK.with(|track| track.set(false));
            assert!(result.is_ok());
            let allocated = ALLOCATED.with(Cell::get);
            assert!(
                allocated < 4096,
                "{kind} exhausted={exhausted} allocated {allocated} additional bytes"
            );
            let capture = decoder.take_capture().unwrap().finish(true);
            assert!(capture.body.is_none());
            assert_eq!(
                capture.reason,
                Some(if exhausted {
                    "memory_budget_exhausted"
                } else if kind == "response.output_text.done" {
                    "response_too_large"
                } else {
                    "no_text"
                })
            );
        }
    }
}
