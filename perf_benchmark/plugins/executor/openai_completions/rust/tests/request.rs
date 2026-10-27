use perf_openai_completions::first_turn_prefix_offset;

#[test]
fn prefix_offset_preserves_escaped_unicode_and_original_bytes() {
    let payload = r#" {"model":"模型","pr\u006fmpt":"\u4f60\\\"好","max_tokens":1} "#.as_bytes();
    let offset = first_turn_prefix_offset(payload).unwrap().unwrap();
    assert_eq!(&payload[offset..offset + 6], br"\u4f60");
    let original: serde_json::Value = serde_json::from_slice(payload).unwrap();
    let mut marked = payload[..offset].to_vec();
    marked.extend_from_slice(br"[rid:test]\n\n");
    marked.extend_from_slice(&payload[offset..]);
    let parsed: serde_json::Value = serde_json::from_slice(&marked).unwrap();
    assert_eq!(
        parsed["prompt"],
        format!("[rid:test]\n\n{}", original["prompt"].as_str().unwrap())
    );
    assert_eq!(parsed["model"], original["model"]);
}

#[test]
fn prompt_must_be_a_string_in_a_valid_request_object() {
    for payload in [
        "",
        "null",
        "[]",
        "{}",
        r#"{"prompt":null}"#,
        r#"{"prompt":7}"#,
        r#"{"prompt":["a"]}"#,
        r#"{"prompt":"a","prompt":"b"}"#,
        r#"{"prompt":"a"} trailing"#,
        r#"{"prompt":"\x"}"#,
    ] {
        assert!(
            first_turn_prefix_offset(payload.as_bytes()).is_err(),
            "{payload}"
        );
    }
    let payload = br#"{"prompt":""}"#;
    assert_eq!(first_turn_prefix_offset(payload).unwrap(), Some(11));
}

#[test]
fn large_prompt_returns_a_byte_offset_without_rebuilding_text() {
    let payload = format!(r#"{{"prompt":"{}"}}"#, "字".repeat(700_000));
    assert_eq!(
        first_turn_prefix_offset(payload.as_bytes()).unwrap(),
        Some(11)
    );
}

#[test]
fn malformed_string_bytes_are_rejected_before_returning_an_offset() {
    for payload in [
        b"{\"prompt\":\"\xff\"}".as_slice(),
        b"{\"prompt\":\"\x01\"}",
        br#"{"prompt":"\uZZZZ"}"#,
        br#"{"prompt":"unterminated\"}"#,
    ] {
        assert!(first_turn_prefix_offset(payload).is_err(), "{payload:?}");
    }
}

#[test]
fn parser_errors_never_include_payload_values() {
    let sentinel = "BODY_CONTENT_SHOULD_NOT_ESCAPE";
    for payload in [
        serde_json::json!(sentinel),
        serde_json::json!({"prompt": [sentinel]}),
        serde_json::json!({"prompt": {"text": sentinel}}),
    ] {
        let bytes = serde_json::to_vec(&payload).unwrap();
        let error = first_turn_prefix_offset(&bytes).expect_err("invalid structure");
        assert!(
            !error.contains(sentinel),
            "parser diagnostic exposed payload content"
        );
    }
}
