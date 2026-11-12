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
    capture: Option<perf_rusthttp::quality::Capture>,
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
#[derive(Default)]
struct Item<'a> {
    kind: String,
    content: Vec<Part>,
    role: Option<&'a serde_json::value::RawValue>,
    capture_duplicates: bool,
}
#[derive(Deserialize)]
#[serde(field_identifier)]
enum ItemField {
    #[serde(rename = "type")]
    Kind,
    #[serde(rename = "content")]
    Content,
    #[serde(rename = "role")]
    Role,
    #[serde(other)]
    Ignore,
}
impl<'de: 'a, 'a> Deserialize<'de> for Item<'a> {
    fn deserialize<D: serde::Deserializer<'de>>(value: D) -> Result<Self, D::Error> {
        struct Fields;
        impl<'de> serde::de::Visitor<'de> for Fields {
            type Value = Item<'de>;
            fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                formatter.write_str("response output item")
            }
            fn visit_map<M: serde::de::MapAccess<'de>>(
                self,
                mut map: M,
            ) -> Result<Self::Value, M::Error> {
                let (mut kind, mut content, mut role) = (None, None, None);
                let (mut seen_role, mut capture_duplicates) = (false, false);
                while let Some(key) = map.next_key::<ItemField>()? {
                    match key {
                        ItemField::Kind => {
                            if kind.is_some() {
                                return Err(serde::de::Error::duplicate_field("type"));
                            }
                            kind = Some(map.next_value::<Option<String>>()?.unwrap_or_default());
                        }
                        ItemField::Content => {
                            if content.is_some() {
                                return Err(serde::de::Error::duplicate_field("content"));
                            }
                            content =
                                Some(map.next_value::<Option<Vec<Part>>>()?.unwrap_or_default());
                        }
                        ItemField::Role => capture_field(
                            &mut map,
                            &mut role,
                            &mut seen_role,
                            &mut capture_duplicates,
                        )?,
                        ItemField::Ignore => {
                            map.next_value::<serde::de::IgnoredAny>()?;
                        }
                    }
                }
                Ok(Item {
                    kind: kind.unwrap_or_default(),
                    content: content.unwrap_or_default(),
                    role,
                    capture_duplicates,
                })
            }
        }
        value.deserialize_map(Fields)
    }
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
struct Response<'a> {
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    status: String,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    #[serde(borrow)]
    output: Vec<Item<'a>>,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    usage: Usage,
    #[serde(deserialize_with = "perf_rusthttp::null_default")]
    incomplete_details: IncompleteDetails,
    #[serde(deserialize_with = "error_report")]
    error: ErrorReport,
}
struct Event<'a> {
    kind: String,
    delta: Option<String>,
    text: Option<&'a serde_json::value::RawValue>,
    output_index: Option<&'a serde_json::value::RawValue>,
    content_index: Option<&'a serde_json::value::RawValue>,
    response: Response<'a>,
    capture_duplicates: bool,
}
#[derive(Deserialize)]
#[serde(field_identifier)]
enum EventField {
    #[serde(rename = "type")]
    Kind,
    #[serde(rename = "delta")]
    Delta,
    #[serde(rename = "response")]
    Response,
    #[serde(rename = "text")]
    Text,
    #[serde(rename = "output_index")]
    OutputIndex,
    #[serde(rename = "content_index")]
    ContentIndex,
    #[serde(other)]
    Ignore,
}
impl<'de> Deserialize<'de> for Event<'de> {
    fn deserialize<D: serde::Deserializer<'de>>(value: D) -> Result<Self, D::Error> {
        struct Fields;
        impl<'de> serde::de::Visitor<'de> for Fields {
            type Value = Event<'de>;
            fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                formatter.write_str("response event")
            }
            fn visit_map<M: serde::de::MapAccess<'de>>(
                self,
                mut map: M,
            ) -> Result<Self::Value, M::Error> {
                let (mut kind, mut delta, mut response) = (None, None, None);
                let (mut text, mut output_index, mut content_index) = (None, None, None);
                let mut seen = [false; 3];
                let mut capture_duplicates = false;
                while let Some(key) = map.next_key::<EventField>()? {
                    match key {
                        EventField::Kind => {
                            if kind.is_some() {
                                return Err(serde::de::Error::duplicate_field("type"));
                            }
                            kind = Some(map.next_value::<Option<String>>()?.unwrap_or_default());
                        }
                        EventField::Delta => {
                            if delta.is_some() {
                                return Err(serde::de::Error::duplicate_field("delta"));
                            }
                            delta = Some(map.next_value::<Option<String>>()?);
                        }
                        EventField::Response => {
                            if response.is_some() {
                                return Err(serde::de::Error::duplicate_field("response"));
                            }
                            response = Some(
                                map.next_value::<Option<Response<'de>>>()?
                                    .unwrap_or_default(),
                            );
                        }
                        EventField::Text => capture_field(
                            &mut map,
                            &mut text,
                            &mut seen[0],
                            &mut capture_duplicates,
                        )?,
                        EventField::OutputIndex => capture_field(
                            &mut map,
                            &mut output_index,
                            &mut seen[1],
                            &mut capture_duplicates,
                        )?,
                        EventField::ContentIndex => capture_field(
                            &mut map,
                            &mut content_index,
                            &mut seen[2],
                            &mut capture_duplicates,
                        )?,
                        EventField::Ignore => {
                            map.next_value::<serde::de::IgnoredAny>()?;
                        }
                    }
                }
                Ok(Event {
                    kind: kind.ok_or_else(|| serde::de::Error::missing_field("type"))?,
                    delta: delta.unwrap_or_default(),
                    response: response.unwrap_or_default(),
                    text,
                    output_index,
                    content_index,
                    capture_duplicates,
                })
            }
        }
        value.deserialize_map(Fields)
    }
}
// Repeated capture-only fields were ignored by the formal decoder before capture
// existed. Consume borrowed values, keep formal parsing unchanged, fail capture closed.
fn capture_field<'de, M: serde::de::MapAccess<'de>>(
    map: &mut M,
    target: &mut Option<&'de serde_json::value::RawValue>,
    seen: &mut bool,
    duplicate: &mut bool,
) -> Result<(), M::Error> {
    let value = map.next_value::<Option<&'de serde_json::value::RawValue>>()?;
    if *seen {
        *duplicate = true;
    } else {
        *target = value;
        *seen = true;
    }
    Ok(())
}
impl Responses {
    fn absorb_response_facts(&mut self, v: &Response<'_>) -> Result<(), DecodeError> {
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
        v: Response<'_>,
        stream: bool,
        omitted_error_budget: bool,
    ) -> Result<(), DecodeError> {
        self.absorb_response_facts(&v)?;
        if let Some(capture) = &mut self.capture {
            if v.output
                .iter()
                .filter(|item| item.kind == "message")
                .count()
                > 1
            {
                capture.reject("multiple_candidates");
            }
            if v.output.iter().any(|item| {
                item.kind == "message"
                    && (item.capture_duplicates
                        || item.role.is_some_and(|role| {
                            !perf_rusthttp::quality::json_text_equals(role, "assistant")
                        }))
            }) {
                capture.reject("ambiguous_answer");
            }
            capture.snapshot(
                v.output
                    .iter()
                    .filter(|item| item.kind == "message")
                    .flat_map(|item| item.content.iter())
                    .filter(|part| part.kind == "output_text")
                    .map(|part| part.text.as_str()),
            );
        }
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
    fn enable_capture(&mut self, budget: perf_rusthttp::quality::QualityBudget) {
        self.capture = Some(perf_rusthttp::quality::Capture::new(budget));
    }
    fn take_capture(&mut self) -> Option<perf_rusthttp::quality::Capture> {
        self.capture.take()
    }
    fn feed(&mut self, data: &[u8], stream: bool) -> Result<DecodedFrame, DecodeError> {
        if !stream {
            let v = serde_json::from_slice(data)?;
            self.response(v, false, false)?;
            return Ok(frame(0, 0, true));
        }
        let v: Event<'_> = serde_json::from_slice(data)?;
        if v.capture_duplicates {
            if let Some(capture) = &mut self.capture {
                capture.reject("ambiguous_answer");
            }
        }
        match v.kind.as_str() {
            "response.output_text.delta" => {
                let delta = v.delta.ok_or(DecodeError::Protocol)?;
                if let Some(capture) = &mut self.capture {
                    if let Some(index) = capture_part(capture, v.output_index, v.content_index) {
                        capture.part_delta(index, &delta);
                    }
                }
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
            "response.output_text.done" => {
                if let Some(capture) = &mut self.capture {
                    if let Some(index) = capture_part(capture, v.output_index, v.content_index) {
                        if let Some(text) = v.text {
                            capture.part_snapshot(index, text);
                        }
                    }
                }
                Ok(frame(0, 0, false))
            }
            "response.created"
            | "response.queued"
            | "response.in_progress"
            | "response.output_item.added"
            | "response.output_item.done"
            | "response.content_part.added"
            | "response.content_part.done"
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

// These fields belong only to optional capture. Their types must never alter
// the formal decoder result, including when a provider sends unknown extensions.
fn capture_part(
    capture: &mut perf_rusthttp::quality::Capture,
    output: Option<&serde_json::value::RawValue>,
    content: Option<&serde_json::value::RawValue>,
) -> Option<i64> {
    let index = |raw: Option<&serde_json::value::RawValue>| match raw {
        None => Some(0),
        Some(raw) => raw.get().parse::<i64>().ok().filter(|value| *value >= 0),
    };
    match (index(output), index(content)) {
        (Some(output), Some(content)) => {
            capture.candidate(output);
            Some(content)
        }
        _ => {
            capture.reject("ambiguous_answer");
            None
        }
    }
}
