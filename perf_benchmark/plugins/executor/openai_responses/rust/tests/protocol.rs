#[path = "../src/decoder.rs"]
mod decoder;
use perf_rustprocess::Command;
#[test]
fn rejects_invalid_protocol_inputs() {
    let mut command = Command::default();
    command.expectations.insert("count".into(), 2);
    command.expectations.insert("top_n".into(), 2);
    for body in [
        r#"{"type":"response.failed","response":{"status":"completed"}}"#,
        r#"{"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":-1}}}"#,
        r#"{"type":"response.output_text.delta"}"#,
        r#"{"type":"unknown"}"#,
        r#"null"#,
    ] {
        let mut decoder = decoder::create(&command);
        let error = decoder
            .feed(body.as_bytes(), true)
            .err()
            .or_else(|| decoder.finish("succeeded").1);
        assert!(error.is_some(), "accepted {body}");
    }
}
#[test]
fn partial_cancellation_does_not_invent_usage() {
    let mut decoder = decoder::create(&Command::default());
    let (content, error) = decoder.finish("cancelled");
    assert!(error.is_none());
    assert!(content.usage.is_empty());
    assert!(decoder.finish("succeeded").1.is_some());
}

#[test]
fn explicit_null_usage_does_not_create_zero_tokens() {
    let mut decoder = decoder::create(&Command::default());
    decoder
        .feed(
            br#"{"status":"completed","output":null,"usage":null}"#,
            false,
        )
        .unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert!(content.usage.is_empty());
    assert_eq!(content.kind, "non_text");
}

#[test]
fn refusal_reasoning_and_unknown_output_types() {
    for (output, valid) in [
        (
            r#"[{"type":"message","content":[{"type":"refusal"}]},{"type":"reasoning"}]"#,
            true,
        ),
        (
            r#"[{"type":"message","content":[{"type":"unknown"}]}]"#,
            false,
        ),
        (r#"[{"type":"unknown"}]"#, false),
    ] {
        let mut decoder = decoder::create(&Command::default());
        let body = format!(r#"{{"status":"completed","output":{output}}}"#);
        assert_eq!(decoder.feed(body.as_bytes(), false).is_ok(), valid);
        if valid {
            let (content, error) = decoder.finish("succeeded");
            assert!(error.is_none());
            assert_eq!(content.kind, "non_text");
            assert_eq!(content.chars, 0);
        }
    }
}
