use serde_json::value::RawValue;

/// Locate the bytes after a borrowed JSON string's opening quote.
pub fn string_content_offset(payload: &[u8], value: &RawValue) -> Result<usize, String> {
    let raw = value.get().as_bytes();
    if raw.first() != Some(&b'"') {
        return Err("prefix text must be a JSON string".to_owned());
    }
    let offset = (raw.as_ptr() as usize)
        .checked_sub(payload.as_ptr() as usize)
        .filter(|start| *start <= payload.len() && raw.len() <= payload.len() - *start)
        .ok_or_else(|| "prefix text must borrow the original payload".to_owned())?;
    Ok(offset + 1)
}
