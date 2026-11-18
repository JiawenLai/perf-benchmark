pub mod binding;
mod body;
pub mod http;
pub mod json;
pub mod quality;
pub mod sse;
mod transport;
pub mod types;
pub use body::inspect_immutable_bytes;
use std::collections::BTreeMap;
pub use types::{Command, ResponseFrames};

#[cfg(test)]
#[path = "../tests/support/mod.rs"]
mod test_support;

#[derive(Default)]
pub struct Content {
    pub kind: &'static str,
    pub chars: i64,
    pub usage: BTreeMap<String, i64>,
    pub finish: String,
    pub incomplete_reason: Option<String>,
    pub response_error: Option<bool>,
    pub response_error_code: Option<String>,
    pub continuation: Option<serde_json::Value>,
    pub valid: bool,
}
#[derive(Debug, Clone, Copy)]
pub enum DecodeError {
    Protocol,
    Incomplete,
    ResponseIncomplete,
    ResponseFailed,
}
impl From<serde_json::Error> for DecodeError {
    fn from(_: serde_json::Error) -> Self {
        Self::Protocol
    }
}
pub const OUTPUT_CONTENT: i64 = 1;
pub const OUTPUT_REASONING: i64 = 2;
pub const OUTPUT_TOOL: i64 = 4;
pub const OUTPUT_REFUSAL: i64 = 8;
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DecodedFrame {
    pub output_components: i64,
    pub delta_chars: i64,
    pub completed: bool,
}
pub trait Decoder: Send {
    fn enable_capture(&mut self, _budget: quality::QualityBudget) {}
    fn take_capture(&mut self) -> Option<quality::Capture> {
        None
    }
    fn feed(&mut self, data: &[u8], streaming: bool) -> Result<DecodedFrame, DecodeError>;
    fn tracks_frame_layouts(&self) -> bool {
        false
    }
    fn feed_received(
        &mut self,
        data: &[u8],
        streaming: bool,
        _received_ns: i64,
        _layout: sse::FrameLayout,
    ) -> Result<DecodedFrame, DecodeError> {
        self.feed(data, streaming)
    }
    fn take_response_frames(&mut self) -> Option<Box<ResponseFrames>> {
        None
    }
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>);
}
#[cfg(unix)]
pub fn now() -> i64 {
    use nix::time::{clock_gettime, ClockId};
    #[cfg(target_os = "macos")]
    let clock = ClockId::from_raw(nix::libc::CLOCK_UPTIME_RAW);
    #[cfg(not(target_os = "macos"))]
    let clock = ClockId::CLOCK_MONOTONIC;
    let value = clock_gettime(clock).expect("monotonic clock unavailable");
    value.tv_sec() * 1_000_000_000 + value.tv_nsec()
}

#[cfg(windows)]
pub fn now() -> i64 {
    use std::sync::LazyLock;
    use windows_sys::Win32::System::Performance::{
        QueryPerformanceCounter, QueryPerformanceFrequency,
    };
    static FREQUENCY: LazyLock<i64> = LazyLock::new(|| {
        let mut frequency = 0;
        // SAFETY: the API writes one i64 to this live local variable.
        assert_ne!(unsafe { QueryPerformanceFrequency(&mut frequency) }, 0);
        assert!(frequency > 0);
        frequency
    });
    let frequency = *FREQUENCY;
    let mut ticks = 0;
    // SAFETY: the API writes one i64 to this live local variable.
    assert_ne!(unsafe { QueryPerformanceCounter(&mut ticks) }, 0);
    // CPython uses this same counter and integer conversion, without an IPC offset.
    i64::try_from(i128::from(ticks) * 1_000_000_000 / i128::from(frequency))
        .expect("performance clock overflow")
}
// Optional JSON containers treat null as absent, without making missing usage
// look like a measured zero.
pub fn null_default<'de, T, D>(deserializer: D) -> Result<T, D::Error>
where
    T: serde::Deserialize<'de> + Default,
    D: serde::Deserializer<'de>,
{
    Ok(<Option<T> as serde::Deserialize>::deserialize(deserializer)?.unwrap_or_default())
}
pub fn error_present<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<bool, D::Error> {
    let _ = <serde::de::IgnoredAny as serde::Deserialize>::deserialize(deserializer)?;
    Ok(true)
}
