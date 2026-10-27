use perf_rusthttp::json::string_content_offset;
use serde::Deserialize;
use serde_json::value::RawValue;
use std::borrow::Cow;

#[derive(Deserialize)]
struct Request<'a> {
    #[serde(borrow)]
    messages: Vec<Message<'a>>,
}

#[derive(Deserialize)]
struct Message<'a> {
    #[serde(borrow)]
    role: Cow<'a, str>,
    #[serde(borrow)]
    content: Option<&'a RawValue>,
}

#[derive(Deserialize)]
struct Part<'a> {
    #[serde(borrow, rename = "type")]
    kind: Cow<'a, str>,
    #[serde(borrow)]
    text: Option<&'a RawValue>,
}

fn message_offset(payload: &[u8], message: Message<'_>) -> Result<Option<usize>, String> {
    if message.role != "user" {
        return Ok(None);
    }
    let content = message
        .content
        .ok_or_else(|| "first user message has no text content".to_owned())?;
    if content.get().starts_with('"') {
        return string_content_offset(payload, content).map(Some);
    }
    // Serde type diagnostics can contain request text; expose only a fixed error.
    let parts: Vec<Part<'_>> = serde_json::from_str(content.get())
        .map_err(|_| "invalid JSON request structure".to_owned())?;
    let text = parts
        .iter()
        .find(|part| part.kind == "text")
        .and_then(|part| part.text)
        .ok_or_else(|| "first user message has no text content".to_owned())?;
    string_content_offset(payload, text).map(Some)
}

pub fn first_turn_prefix_offset(
    payload: &[u8],
    message_only: bool,
) -> Result<Option<usize>, String> {
    if message_only {
        let message = serde_json::from_slice(payload)
            .map_err(|_| "invalid JSON request structure".to_owned())?;
        return message_offset(payload, message);
    }
    let request: Request<'_> =
        serde_json::from_slice(payload).map_err(|_| "invalid JSON request structure".to_owned())?;
    match request
        .messages
        .into_iter()
        .find(|message| message.role == "user")
    {
        Some(message) => message_offset(payload, message),
        None => Ok(None),
    }
}
