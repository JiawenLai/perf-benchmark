use perf_rusthttp::{
    Command, Content, DecodeError, DecodedFrame, Decoder, OUTPUT_CONTENT, OUTPUT_REASONING,
    OUTPUT_REFUSAL, OUTPUT_TOOL,
};
use serde::Deserialize;
use std::collections::BTreeMap;
pub(crate) fn frame(output_components: i64, delta_chars: i64, completed: bool) -> DecodedFrame {
    DecodedFrame {
        output_components,
        delta_chars,
        completed,
    }
}
pub fn create(_: &Command) -> Box<dyn Decoder> {
    Box::new(Responses::default())
}
#[derive(Default)]
struct Responses {
    done: bool,
    text: bool,
    tools: bool,
    chars: i64,
    finish: String,
    incomplete_reason: Option<String>,
    response_error: Option<bool>,
    response_error_code: Option<String>,
    usage: BTreeMap<String, i64>,
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct Part {
    #[serde(rename = "type")]
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    kind: String,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    text: String,
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct Item {
    #[serde(rename = "type")]
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    kind: String,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    content: Vec<Part>,
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct Details {
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    cached_tokens: Option<i64>,
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct Usage {
    input_tokens: Option<i64>,
    output_tokens: Option<i64>,
    total_tokens: Option<i64>,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    input_tokens_details: Details,
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct IncompleteDetails {
    reason: Option<String>,
}
#[derive(Default)]
struct ErrorReport {
    reported: Option<bool>,
    code: Option<String>,
}
fn error_report<'de, D: serde::Deserializer<'de>>(value: D) -> Result<ErrorReport, D::Error> {
    let value = serde_json::Value::deserialize(value)?;
    let code = value
        .get("code")
        .and_then(serde_json::Value::as_str)
        .filter(|code| {
            !code.is_empty()
                && code.len() <= 128
                && code.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.' | b':')
                })
        })
        .map(str::to_owned);
    Ok(ErrorReport {
        reported: Some(!value.is_null()),
        code,
    })
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct Response {
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    status: String,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    output: Vec<Item>,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    usage: Usage,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    incomplete_details: IncompleteDetails,
    #[serde(deserialize_with = "error_report")]
    error: ErrorReport,
}
#[derive(Deserialize)]
struct Event {
    #[serde(rename = "type")]
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    kind: String,
    delta: Option<String>,
    #[serde(default)]
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    response: Response,
}
impl Responses {
    fn absorb_response_facts(&mut self, v: &Response) -> Result<(), DecodeError> {
        self.finish.clone_from(&v.status);
        self.incomplete_reason
            .clone_from(&v.incomplete_details.reason);
        self.response_error = v.error.reported;
        self.response_error_code.clone_from(&v.error.code);
        for (key, value) in [
            ("prompt_tokens", v.usage.input_tokens),
            ("completion_tokens", v.usage.output_tokens),
            ("total_tokens", v.usage.total_tokens),
            ("cached_tokens", v.usage.input_tokens_details.cached_tokens),
        ] {
            if let Some(n) = value {
                if n < 0 {
                    return Err(DecodeError::Protocol);
                }
                self.usage.insert(key.into(), n);
            }
        }
        Ok(())
    }
    fn response(
        &mut self,
        v: Response,
        stream: bool,
        omitted_error_budget: bool,
    ) -> Result<(), DecodeError> {
        self.absorb_response_facts(&v)?;
        for item in v.output {
            match item.kind.as_str() {
                "message" => {
                    for part in item.content {
                        match part.kind.as_str() {
                            "output_text" => {
                                self.text |= !part.text.is_empty();
                                if !stream {
                                    self.chars += part.text.chars().count() as i64;
                                }
                            }
                            "refusal" => {}
                            _ => return Err(DecodeError::Protocol),
                        }
                    }
                }
                "function_call" => self.tools = true,
                "reasoning" => {}
                _ => return Err(DecodeError::Protocol),
            }
        }
        self.done = true;
        if self.response_error == Some(true) {
            return Err(DecodeError::ResponseFailed);
        }
        match self.finish.as_str() {
            "completed" => Ok(()),
            "incomplete"
                if self.incomplete_reason.as_deref() == Some("max_output_tokens")
                    && (self.response_error == Some(false)
                        || (omitted_error_budget && self.response_error.is_none())) =>
            {
                Ok(())
            }
            "incomplete" => Err(DecodeError::ResponseIncomplete),
            "failed" => Err(DecodeError::ResponseFailed),
            _ => Err(DecodeError::Protocol),
        }
    }
}
impl Decoder for Responses {
    fn feed(&mut self, data: &[u8], stream: bool) -> Result<DecodedFrame, DecodeError> {
        if !stream {
            let v = serde_json::from_slice(data)?;
            self.response(v, false, false)?;
            return Ok(frame(0, 0, true));
        }
        let v: Event = serde_json::from_slice(data)?;
        match v.kind.as_str() {
            "response.output_text.delta" => {
                let delta = v.delta.ok_or(DecodeError::Protocol)?;
                let chars = delta.chars().count() as i64;
                self.chars += chars;
                // An output_text delta is content even when the string is empty.
                // The terminal full-text snapshot is a different event and is not sampled.
                self.text = true;
                Ok(frame(OUTPUT_CONTENT, chars, false))
            }
            "response.reasoning_text.delta" => {
                let delta = v.delta.ok_or(DecodeError::Protocol)?;
                let chars = delta.chars().count() as i64;
                Ok(frame(OUTPUT_REASONING, chars, false))
            }
            "response.function_call_arguments.delta" => {
                let delta = v.delta.ok_or(DecodeError::Protocol)?;
                self.tools = true;
                Ok(frame(OUTPUT_TOOL, delta.chars().count() as i64, false))
            }
            "response.refusal.delta" => {
                let chars = v.delta.unwrap_or_default().chars().count() as i64;
                Ok(frame(OUTPUT_REFUSAL, chars, false))
            }
            "response.completed" | "response.failed" | "response.incomplete" => {
                // vLLM emits response.completed around a max_output_tokens budget
                // object and omits error. That one wrapper is the existing budget
                // success. Missing error stays None; explicit null stays false.
                // Aligned response.incomplete still requires explicit null.
                let vllm_budget = v.kind == "response.completed"
                    && v.response.status == "incomplete"
                    && v.response.incomplete_details.reason.as_deref() == Some("max_output_tokens")
                    && v.response.error.reported != Some(true);
                if v.kind != format!("response.{}", v.response.status) && !vllm_budget {
                    self.absorb_response_facts(&v.response)?;
                    return Err(DecodeError::Protocol);
                }
                // The terminal payload repeats the full text. Do not sample it.
                self.response(v.response, true, vllm_budget)?;
                Ok(frame(0, 0, true))
            }
            "response.created"
            | "response.queued"
            | "response.in_progress"
            | "response.output_item.added"
            | "response.output_item.done"
            | "response.content_part.added"
            | "response.content_part.done"
            | "response.output_text.done"
            | "response.function_call_arguments.done"
            | "response.refusal.done"
            | "response.reasoning_part.added"
            | "response.reasoning_part.done"
            | "response.reasoning_summary_part.added"
            | "response.reasoning_summary_part.done"
            | "response.reasoning_summary_text.delta"
            | "response.reasoning_summary_text.done"
            | "response.reasoning_text.done" => Ok(frame(0, 0, false)),
            _ => Err(DecodeError::Protocol),
        }
    }
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>) {
        (
            Content {
                kind: if self.text && !self.tools {
                    "text"
                } else {
                    "non_text"
                },
                chars: self.chars,
                usage: std::mem::take(&mut self.usage),
                finish: self.finish.clone(),
                incomplete_reason: self.incomplete_reason.clone(),
                response_error: self.response_error,
                response_error_code: self.response_error_code.clone(),
                valid: true,
                ..Default::default()
            },
            if status == "succeeded" && !self.done {
                Some(DecodeError::Incomplete)
            } else {
                None
            },
        )
    }
}
