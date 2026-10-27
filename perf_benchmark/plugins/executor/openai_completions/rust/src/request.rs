use perf_rusthttp::json::string_content_offset;
use serde::Deserialize;
use serde_json::value::RawValue;

#[derive(Deserialize)]
struct Request<'a> {
    #[serde(borrow)]
    prompt: &'a RawValue,
}

pub fn first_turn_prefix_offset(payload: &[u8]) -> Result<Option<usize>, String> {
    // Serde type diagnostics can contain request text; expose only a fixed error.
    let request: Request<'_> =
        serde_json::from_slice(payload).map_err(|_| "invalid JSON request structure".to_owned())?;
    string_content_offset(payload, request.prompt).map(Some)
}
