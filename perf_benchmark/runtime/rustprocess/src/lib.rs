pub mod http;
pub mod sse;
pub mod wire;
use std::collections::BTreeMap;
pub use wire::Command;

#[derive(Default)]
pub struct Content {
    pub kind: &'static str,
    pub chars: i64,
    pub usage: BTreeMap<String, i64>,
    pub finish: String,
    pub continuation: Option<serde_json::Value>,
    pub valid: bool,
}
#[derive(Debug, Clone, Copy)]
pub enum DecodeError {
    Protocol,
    Incomplete,
}
impl From<serde_json::Error> for DecodeError {
    fn from(_: serde_json::Error) -> Self {
        Self::Protocol
    }
}
pub trait Decoder: Send {
    fn feed(&mut self, data: &[u8], streaming: bool) -> Result<(i64, bool), DecodeError>;
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>);
}
pub fn now() -> i64 {
    #[cfg(target_os = "macos")]
    let clock = libc::CLOCK_UPTIME_RAW;
    #[cfg(target_os = "linux")]
    let clock = libc::CLOCK_MONOTONIC;
    let mut value = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // The selected OS clock is the same one used by CPython perf_counter_ns.
    assert_eq!(unsafe { libc::clock_gettime(clock, &mut value) }, 0);
    value.tv_sec * 1_000_000_000 + value.tv_nsec
}
pub fn run(factory: fn(&Command) -> Box<dyn Decoder>) {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
        .unwrap();
    // Keep IPC on a scheduler worker so each body read need not wake the
    // separate block_on thread through its condition variable.
    let result = runtime.block_on(async { tokio::spawn(wire::serve(factory)).await });
    if !matches!(result, Ok(Ok(()))) {
        eprintln!("execution worker failed");
        std::process::exit(1);
    }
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
