use perf_rusthttp::{
    sse::FrameLayout, types::FrameTokenCount, Command, Content, DecodeError, DecodedFrame, Decoder,
    ResponseFrames, OUTPUT_CONTENT, OUTPUT_REASONING, OUTPUT_REFUSAL, OUTPUT_TOOL,
};
use serde_json::{json, Value};
use std::collections::BTreeMap;
pub(crate) fn frame(output_components: i64, delta_chars: i64, completed: bool) -> DecodedFrame {
    DecodedFrame {
        output_components,
        delta_chars,
        completed,
    }
}
pub fn create(cmd: &Command) -> Box<dyn Decoder> {
    Box::new(Chat::new(cmd, None))
}
pub fn create_with_response_frames(cmd: &Command) -> Box<dyn Decoder> {
    Box::new(Chat::new(cmd, Some(Box::default())))
}
pub fn create_with_response_text(cmd: &Command) -> Box<dyn Decoder> {
    Box::new(Chat::new(
        cmd,
        Some(Box::new(ResponseFrames {
            prediction: Some((String::new(), String::new())),
            ..Default::default()
        })),
    ))
}
#[derive(Default)]
struct Chat {
    capture: Option<perf_rusthttp::quality::Capture>,
    response_frames: Option<Box<ResponseFrames>>,
    retain: bool,
    stream: bool,
    done: bool,
    chars: i64,
    usage: BTreeMap<String, i64>,
    finish: String,
    text: String,
    reasoning: String,
    tools: BTreeMap<i64, Value>,
    function: BTreeMap<String, String>,
    saw_output: bool,
}
fn truthy(value: &Value) -> bool {
    match value {
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(fields) => !fields.is_empty(),
        Value::Bool(flag) => *flag,
        Value::Number(_) | Value::Null => false,
    }
}
// vLLM #62341 (`dcf8158cdc`): content-free chunks are not streamed output.
// A token that decodes to "" is `content: ""` with no `role`.
// Empty reasoning, empty tool_calls, and an empty function_call object are not.
// A non-empty tool_calls array with blank name/arguments is still a tool event.
fn output_mask(delta: &Value) -> i64 {
    let Some(fields) = delta.as_object() else {
        return 0;
    };
    let mut mask = 0;
    if fields.get("content").is_some_and(truthy)
        || (fields.get("content").and_then(Value::as_str) == Some("")
            && !fields.contains_key("role"))
    {
        mask |= OUTPUT_CONTENT;
    }
    if fields.get("reasoning").is_some_and(truthy)
        || fields.get("reasoning_content").is_some_and(truthy)
    {
        mask |= OUTPUT_REASONING;
    }
    if fields.get("tool_calls").is_some_and(truthy)
        || fields.get("function_call").is_some_and(truthy)
    {
        mask |= OUTPUT_TOOL;
    }
    if fields.get("refusal").is_some_and(truthy) {
        mask |= OUTPUT_REFUSAL;
    }
    mask
}
fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn append_prediction(
    prediction: &mut (String, String),
    value: &Value,
    streaming: bool,
) -> Option<()> {
    let Some(choices) = value.get("choices") else {
        return Some(());
    };
    for choice in choices.as_array()? {
        let message = choice
            .get(if streaming { "delta" } else { "message" })?
            .as_object()?;
        let field = |key| match message.get(key) {
            None | Some(Value::Null) => Some(""),
            Some(value) => value.as_str(),
        };
        let reasoning = field("reasoning_content")?;
        prediction.0.push_str(if reasoning.is_empty() {
            field("reasoning")?
        } else {
            reasoning
        });
        prediction.1.push_str(field("content")?);
    }
    Some(())
}
// EvalScope #1887 / v1.14: HTTP 200 SSE `{"error": ...}` (non-null) or flat
// `{"object":"error",...}` (older vLLM) is a protocol failure. `error: null`
// is not. This runs in feed(), so a later `[DONE]` cannot succeed via the
// tokenless `!saw_output` finish gate after partial output.
fn in_band_error(value: &Value) -> bool {
    value.get("error").is_some_and(|error| !error.is_null())
        || value.get("object").and_then(Value::as_str) == Some("error")
}
// Milliseconds stay as IEEE-754 bits. The metric boundary divides by 1000
// into public seconds. Booleans, strings, null, and non-finite numbers are
// unavailable. Neither value being usable omits both fields.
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
fn count(v: &Value) -> i64 {
    text(v).chars().count() as i64
}
fn reason(v: &Value) -> String {
    match text(v) {
        "stop" | "length" | "tool_calls" | "function_call" | "content_filter" => text(v).into(),
        _ => String::new(),
    }
}
impl Chat {
    fn new(cmd: &Command, response_frames: Option<Box<ResponseFrames>>) -> Self {
        Self {
            retain: cmd.retain,
            stream: cmd.stream,
            response_frames,
            ..Default::default()
        }
    }
    fn tools(&mut self, value: &Value, streaming: bool) -> i64 {
        let mut chars = 0;
        if let Some(tools) = value["tool_calls"].as_array() {
            for (position, raw) in tools.iter().enumerate() {
                if !raw.is_object() {
                    continue;
                }
                let function = &raw["function"];
                chars += count(&function["name"]) + count(&function["arguments"]);
                if !self.retain {
                    continue;
                }
                if !streaming {
                    self.tools.insert(position as i64, raw.clone());
                    continue;
                }
                let index = raw["index"].as_i64().unwrap_or(0);
                let current = self.tools.entry(index).or_insert_with(
                    || json!({"id":"", "type":"function", "function":{"name":"", "arguments":""}}),
                );
                for key in ["id", "type"] {
                    if !text(&raw[key]).is_empty() {
                        current[key] = raw[key].clone();
                    }
                }
                for key in ["name", "arguments"] {
                    current["function"][key] = Value::String(format!(
                        "{}{}",
                        text(&current["function"][key]),
                        text(&function[key])
                    ));
                }
            }
        }
        if let Some(function) = value["function_call"].as_object() {
            for key in ["name", "arguments"] {
                let value = function.get(key).map(text).unwrap_or("");
                chars += value.chars().count() as i64;
                if self.retain {
                    if streaming {
                        self.function.entry(key.into()).or_default().push_str(value);
                    } else {
                        self.function.insert(key.into(), value.into());
                    }
                }
            }
        }
        chars
    }
    fn decode(
        &mut self,
        data: &[u8],
        streaming: bool,
        received_ns: Option<i64>,
    ) -> Result<DecodedFrame, DecodeError> {
        if streaming && data == b"[DONE]" {
            self.done = true;
            return Ok(frame(0, 0, true));
        }
        let v: Value = serde_json::from_slice(data)?;
        if let (Some(frames), Some(at)) = (&mut self.response_frames, received_ns) {
            frames.received_ns.push(at);
            if let Some(prediction) = &mut frames.prediction {
                if append_prediction(prediction, &v, streaming).is_none() {
                    frames.prediction = None;
                }
            }
            if let Some(usage) = v["usage"].as_object().filter(|usage| !usage.is_empty()) {
                let counts = frames.usage.get_or_insert_with(BTreeMap::new);
                for key in ["prompt_tokens", "completion_tokens"] {
                    if let Some(value) = usage.get(key) {
                        let count = if value.is_null() {
                            FrameTokenCount::Null
                        } else if let Some(n) = value.as_i64().filter(|n| *n >= 0) {
                            FrameTokenCount::Count(n)
                        } else {
                            FrameTokenCount::Invalid
                        };
                        counts.insert(key, count);
                    } else {
                        counts.remove(key);
                    }
                }
            }
        }
        if !v.is_object() || in_band_error(&v) {
            return Err(DecodeError::Protocol);
        }
        for key in ["prompt_tokens", "completion_tokens", "total_tokens"] {
            if let Some(n) = v["usage"][key].as_i64().filter(|n| *n >= 0) {
                self.usage.insert(key.into(), n);
            }
        }
        if let Some(n) = v["usage"]["prompt_tokens_details"]["cached_tokens"].as_i64() {
            self.usage.insert("cached_tokens".into(), n);
        }
        // vLLM #55809 puts per-request metrics on the final usage chunk.
        // A later metrics object replaces the previous one. Null is not an object
        // and leaves an earlier reading in place. This does not create an output event.
        if let Some(metrics) = v.get("metrics") {
            remember_server_timing(&mut self.usage, metrics);
        }
        let choices = v["choices"].as_array();
        if let Some(capture) = &mut self.capture {
            if choices.is_some_and(|choices| choices.len() > 1) {
                capture.reject("multiple_candidates");
            }
            for choice in choices.into_iter().flatten() {
                let index = choice["index"].as_i64().unwrap_or(0);
                capture.candidate(index);
                if index != 0 {
                    capture.reject("multiple_candidates");
                }
                let message = &choice["message"];
                for role in [&message["role"], &choice["delta"]["role"]] {
                    if !role.is_null() && role.as_str() != Some("assistant") {
                        capture.reject("ambiguous_answer");
                    }
                }
                if let Some(delta) = choice["delta"]["content"].as_str() {
                    capture.delta(delta);
                }
                if let Some(answer) = message["content"].as_str() {
                    capture.snapshot(std::iter::once(answer));
                } else if !message["content"].is_null()
                    || (!choice["delta"]["content"].is_null()
                        && !choice["delta"]["content"].is_string())
                {
                    capture.reject("ambiguous_answer");
                }
            }
        }
        if !streaming {
            let choice = choices
                .and_then(|v| v.first())
                .ok_or(DecodeError::Protocol)?;
            let message = &choice["message"];
            if !message.is_object() {
                return Err(DecodeError::Protocol);
            }
            self.finish = reason(&choice["finish_reason"]);
            let thought = message
                .get("reasoning_content")
                .unwrap_or(&message["reasoning"]);
            self.chars += count(&message["content"]) + count(thought) + self.tools(message, false);
            if self.retain {
                self.text.push_str(text(&message["content"]));
                self.reasoning.push_str(text(thought));
            }
            self.done = true;
            return Ok(frame(0, 0, true));
        }
        let mut chars = 0;
        let mut mask = 0;
        for choice in choices.into_iter().flatten() {
            if choice["finish_reason"].is_string() {
                self.finish = reason(&choice["finish_reason"]);
            }
            let delta = &choice["delta"];
            let thought = if text(&delta["reasoning_content"]).is_empty() {
                &delta["reasoning"]
            } else {
                &delta["reasoning_content"]
            };
            chars += count(&delta["content"])
                + count(thought)
                + self.tools(delta, true)
                + count(&delta["refusal"]);
            // Several kinds in one SSE frame share one mask and one sample.
            mask |= output_mask(delta);
            if self.retain {
                self.text.push_str(text(&delta["content"]));
                self.reasoning.push_str(text(thought));
            }
        }
        self.chars += chars;
        self.saw_output |= mask != 0;
        Ok(frame(mask, chars, false))
    }
}
impl Decoder for Chat {
    fn enable_capture(&mut self, budget: perf_rusthttp::quality::QualityBudget) {
        self.capture = Some(perf_rusthttp::quality::Capture::new(budget));
    }
    fn take_capture(&mut self) -> Option<perf_rusthttp::quality::Capture> {
        self.capture.take()
    }
    fn feed(&mut self, data: &[u8], streaming: bool) -> Result<DecodedFrame, DecodeError> {
        self.decode(data, streaming, None)
    }
    fn tracks_frame_layouts(&self) -> bool {
        self.response_frames.is_some()
    }
    fn feed_received(
        &mut self,
        data: &[u8],
        streaming: bool,
        received_ns: i64,
        layout: FrameLayout,
    ) -> Result<DecodedFrame, DecodeError> {
        let clock = match layout {
            FrameLayout::SingleData => Some(received_ns),
            FrameLayout::CommentFirst | FrameLayout::IdFirst if data != b"[DONE]" => None,
            _ => {
                // The whole-group reader rejects a mixed frame or keeps reading
                // past a prefixed terminator. Its timeline cannot be reconstructed.
                self.response_frames = None;
                None
            }
        };
        self.decode(data, streaming, clock)
    }
    fn take_response_frames(&mut self) -> Option<Box<ResponseFrames>> {
        self.response_frames.take()
    }
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>) {
        let error = if status == "succeeded" && !self.done {
            Some(DecodeError::Incomplete)
        } else if status == "succeeded" && self.stream && !self.saw_output {
            Some(DecodeError::Protocol)
        } else {
            None
        };
        let status = if error.is_some() { "failed" } else { status };
        let has_tool = !self.tools.is_empty() || self.function.values().any(|v| !v.is_empty());
        let valid = !(status != "succeeded"
            && has_tool
            && self.finish != "tool_calls"
            && self.finish != "function_call");
        let continuation = if self.retain && status != "failed" && valid {
            let mut message = json!({"role":"assistant", "content":std::mem::take(&mut self.text)});
            if !self.reasoning.is_empty() {
                message["reasoning_content"] = Value::String(std::mem::take(&mut self.reasoning));
            }
            if !self.tools.is_empty() {
                message["tool_calls"] =
                    Value::Array(std::mem::take(&mut self.tools).into_values().collect());
            }
            if self.function.values().any(|v| !v.is_empty()) {
                message["function_call"] = json!(self.function);
            }
            Some(message)
        } else {
            None
        };
        (
            Content {
                chars: self.chars,
                usage: std::mem::take(&mut self.usage),
                finish: self.finish.clone(),
                continuation,
                valid,
                ..Default::default()
            },
            error,
        )
    }
}
