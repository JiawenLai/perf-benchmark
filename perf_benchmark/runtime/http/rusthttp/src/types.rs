use std::collections::BTreeMap;
#[derive(Default, pyo3::FromPyObject)]
#[pyo3(from_item_all)]
pub struct Command {
    pub expectations: BTreeMap<String, i64>,
    pub notify_start: bool,
    pub session_id: String,
    pub connection_scope: String,
    pub verify_ssl: bool,
    pub body_length: i64,
    pub url: String,
    pub method: String,
    pub headers: BTreeMap<String, String>,
    pub stream: bool,
    pub retain: bool,
    pub timeout: f64,
    pub plan: Plan,
}
#[derive(Default, pyo3::FromPyObject)]
#[pyo3(from_item_all)]
pub struct Plan {
    pub after_outputs: Option<i64>,
    pub after_first_output_ms: Option<f64>,
    pub action: String,
}
#[derive(Debug, PartialEq, Eq)]
pub enum FrameTokenCount {
    Null,
    Count(i64),
    Invalid,
}
#[derive(Default)]
pub struct ResponseFrames {
    pub received_ns: Vec<i64>,
    pub usage: Option<BTreeMap<&'static str, FrameTokenCount>>,
    pub prediction: Option<(String, String)>,
}
#[derive(Default)]
pub struct Outcome {
    pub quality: Option<crate::quality::Captured>,
    pub started_ns: Option<i64>,
    pub completed_ns: Option<i64>,
    pub http_status: Option<u16>,
    pub status: &'static str,
    pub error: Option<String>,
    pub error_origin: Option<&'static str>,
    pub retryable: bool,
    pub samples: Vec<[i64; 3]>,
    pub response_frames: Option<Box<ResponseFrames>>,
    pub output_chars: i64,
    pub usage: BTreeMap<String, i64>,
    pub finish_reason: Option<String>,
    pub incomplete_reason: Option<String>,
    pub response_error: Option<bool>,
    pub response_error_code: Option<String>,
    pub continuation: Option<serde_json::Value>,
    pub continuation_valid: bool,
    pub output_kind: &'static str,
    pub trigger_ns: Option<i64>,
    pub decision_ns: Option<i64>,
    pub applied_ns: Option<i64>,
}
