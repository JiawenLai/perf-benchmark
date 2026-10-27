use perf_rusthttp::json::string_content_offset;
use serde::Deserialize;
use serde_json::value::RawValue;
use std::borrow::Cow;

#[derive(Deserialize)]
struct Request<'a> {
    #[serde(borrow)]
    input: &'a RawValue,
}

#[derive(Deserialize)]
struct Item<'a> {
    #[serde(borrow)]
    role: Option<Cow<'a, str>>,
    #[serde(borrow, rename = "type")]
    kind: Option<Cow<'a, str>>,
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

pub fn first_turn_prefix_offset(payload: &[u8]) -> Result<Option<usize>, String> {
    // Serde type diagnostics can contain request text; expose only a fixed error.
    let request: Request<'_> =
        serde_json::from_slice(payload).map_err(|_| "invalid JSON request structure".to_owned())?;
    if request.input.get().starts_with('"') {
        return string_content_offset(payload, request.input).map(Some);
    }
    let items: Vec<Item<'_>> = serde_json::from_str(request.input.get())
        .map_err(|_| "invalid JSON request structure".to_owned())?;
    for item in items {
        if item.role.is_none() && (item.kind.is_none() || item.kind.as_deref() == Some("message")) {
            return Err("response input message must have a role".to_owned());
        }
        if item.role.as_deref() != Some("user") {
            continue;
        }
        let content = item
            .content
            .ok_or_else(|| "first user message has no text content".to_owned())?;
        if content.get().starts_with('"') {
            return string_content_offset(payload, content).map(Some);
        }
        let parts: Vec<Part<'_>> = serde_json::from_str(content.get())
            .map_err(|_| "invalid JSON request structure".to_owned())?;
        let text = parts
            .iter()
            .find(|part| part.kind == "input_text")
            .and_then(|part| part.text)
            .ok_or_else(|| "first user message has no text content".to_owned())?;
        return string_content_offset(payload, text).map(Some);
    }
    Ok(None)
}
