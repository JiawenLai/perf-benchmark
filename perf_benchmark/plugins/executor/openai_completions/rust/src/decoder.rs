use perf_rusthttp::{Command, Content, DecodeError, DecodedFrame, Decoder, OUTPUT_CONTENT};
pub(crate) fn frame(output_components: i64, delta_chars: i64, completed: bool) -> DecodedFrame {
    DecodedFrame {
        output_components,
        delta_chars,
        completed,
    }
}
use serde::Deserialize;
use serde_json::Value;
use std::collections::BTreeMap;
pub fn create(cmd: &Command) -> Box<dyn Decoder> {
    Box::new(Completion {
        expected: *cmd.expectations.get("output_tokens").unwrap_or(&0),
        ..Default::default()
    })
}
#[derive(Default)]
struct Completion {
    capture: Option<perf_rusthttp::quality::Capture>,
    expected: i64,
    done: bool,
    seen: bool,
    chars: i64,
    finish: String,
    usage: BTreeMap<String, i64>,
}
#[derive(Deserialize)]
struct Choice {
    #[serde(default, deserialize_with = "perf_rusthttp::null_default")]
    index: i64,
    text: Option<String>,
    finish_reason: Option<String>,
}
#[derive(Deserialize)]
struct Response {
    #[serde(default, deserialize_with = "perf_rusthttp::null_default")]
    choices: Vec<Choice>,
    #[serde(default, deserialize_with = "perf_rusthttp::null_default")]
    usage: BTreeMap<String, Value>,
    #[serde(default)]
    metrics: Value,
    #[serde(default, deserialize_with = "perf_rusthttp::error_present")]
    error: bool,
}
// Same vLLM #55809 object as Chat: queue_time_ms and time_to_first_token_ms
// are milliseconds on the final usage chunk or the non-stream body.
fn remember_server_timing(usage: &mut BTreeMap<String, i64>, metrics: &Value) {
    let Some(object) = metrics.as_object() else {
        return;
    };
    usage.remove("server_queue_time_ms_bits");
    usage.remove("server_ttft_ms_bits");
    usage.remove("server_timing_seen");
    let queue = metric_ms_bits(object.get("queue_time_ms"));
    let ttft = metric_ms_bits(object.get("time_to_first_token_ms"));
    if queue.is_none() && ttft.is_none() {
        return;
    }
    usage.insert("server_timing_seen".into(), 1);
    if let Some(bits) = queue {
        usage.insert("server_queue_time_ms_bits".into(), bits);
    }
    if let Some(bits) = ttft {
        usage.insert("server_ttft_ms_bits".into(), bits);
    }
}
fn metric_ms_bits(value: Option<&Value>) -> Option<i64> {
    let ms = value?.as_f64().filter(|ms| ms.is_finite())?;
    Some(ms.to_bits() as i64)
}
impl Decoder for Completion {
    fn enable_capture(&mut self, budget: perf_rusthttp::quality::QualityBudget) {
        self.capture = Some(perf_rusthttp::quality::Capture::new(budget));
    }
    fn take_capture(&mut self) -> Option<perf_rusthttp::quality::Capture> {
        self.capture.take()
    }
    fn feed(&mut self, data: &[u8], streaming: bool) -> Result<DecodedFrame, DecodeError> {
        if streaming && data == b"[DONE]" {
            self.done = true;
            return Ok(frame(0, 0, true));
        }
        let v: Response = serde_json::from_slice(data)?;
        if let Some(capture) = &mut self.capture {
            if v.choices.len() > 1 {
                capture.reject("multiple_candidates");
            }
            for choice in &v.choices {
                capture.candidate(choice.index);
                if choice.index != 0 {
                    capture.reject("multiple_candidates");
                }
                if let Some(answer) = &choice.text {
                    capture.delta(answer);
                }
            }
        }
        if v.error || v.choices.len() > 1 || (!streaming && v.choices.len() != 1) {
            return Err(DecodeError::Protocol);
        }
        for key in ["prompt_tokens", "completion_tokens", "total_tokens"] {
            if let Some(value) = v.usage.get(key).filter(|v| !v.is_null()) {
                let n = value
                    .as_i64()
                    .filter(|n| *n >= 0)
                    .ok_or(DecodeError::Protocol)?;
                self.usage.insert(key.into(), n);
            }
        }
        if let Some(value) = v
            .usage
            .get("prompt_tokens_details")
            .and_then(|v| v.get("cached_tokens"))
            .filter(|v| !v.is_null())
        {
            let n = value
                .as_i64()
                .filter(|n| *n >= 0)
                .ok_or(DecodeError::Protocol)?;
            self.usage.insert("cached_tokens".into(), n);
        }
        remember_server_timing(&mut self.usage, &v.metrics);
        let mut chars = 0;
        for choice in v.choices {
            if choice.index != 0 {
                return Err(DecodeError::Protocol);
            }
            chars += choice.text.ok_or(DecodeError::Protocol)?.chars().count() as i64;
            self.seen = true;
            if let Some(reason) = choice.finish_reason {
                if !matches!(reason.as_str(), "stop" | "length" | "content_filter") {
                    return Err(DecodeError::Protocol);
                }
                self.finish = reason;
            }
        }
        self.chars += chars;
        if !streaming {
            self.done = true;
            return Ok(frame(0, 0, true));
        }
        let components = if chars > 0 { OUTPUT_CONTENT } else { 0 };
        Ok(frame(components, chars, false))
    }
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>) {
        let error = if status == "succeeded" && (!self.done || !self.seen || self.finish.is_empty())
        {
            Some(DecodeError::Incomplete)
        } else if status == "succeeded"
            && self.expected > 0
            && self.usage.get("completion_tokens") != Some(&self.expected)
        {
            Some(DecodeError::Protocol)
        } else {
            None
        };
        (
            Content {
                chars: self.chars,
                usage: std::mem::take(&mut self.usage),
                finish: self.finish.clone(),
                valid: true,
                ..Default::default()
            },
            error,
        )
    }
}
