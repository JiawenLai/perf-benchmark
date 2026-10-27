use perf_openai_responses::first_turn_prefix_offset;

#[test]
fn input_string_and_first_user_text_are_selected() {
    let payload = r#"{"instructions":"系统","in\u0070ut":"\u4f60好"}"#.as_bytes();
    let offset = first_turn_prefix_offset(payload).unwrap().unwrap();
    assert_eq!(&payload[offset..offset + 6], br"\u4f60");
    let payload = br#"{"input":[{"type":"function_call_output","call_id":"x","output":"result"},{"role":"system","content":"s"},{"role":"u\u0073er","content":[{"type":"input_image","image_url":"x"},{"type":"input_te\u0078t","text":"first"},{"type":"input_text","text":"later"}]},{"role":"user","content":"last"}]}"#;
    let offset = first_turn_prefix_offset(payload).unwrap().unwrap();
    assert!(payload[offset..].starts_with(b"first\""));
    let payload = br#"{"input":[{"role":"user","content":""}]}"#;
    let offset = first_turn_prefix_offset(payload).unwrap().unwrap();
    assert_eq!(payload[offset], b'"');
}

#[test]
fn no_user_returns_none_but_invalid_first_user_is_not_skipped() {
    for payload in [
        r#"{"input":[]}"#,
        r#"{"input":[{"role":"assistant","content":null}]}"#,
        r#"{"input":[{"type":"function_call","name":"f","arguments":"{}"}]}"#,
    ] {
        assert_eq!(first_turn_prefix_offset(payload.as_bytes()).unwrap(), None);
    }
    for content in [
        "null",
        "7",
        "{}",
        "[]",
        r#"[{"type":"input_image"}]"#,
        r#"[{"type":"input_text","text":false},{"type":"input_text","text":"later"}]"#,
        r#"[{"type":"input_text"},{"type":"input_text","text":"later"}]"#,
    ] {
        let payload = format!(
            r#"{{"input":[{{"role":"user","content":{content}}},{{"role":"user","content":"later"}}]}}"#
        );
        assert!(
            first_turn_prefix_offset(payload.as_bytes()).is_err(),
            "{content}"
        );
    }
}

#[test]
fn malformed_objects_and_json_are_rejected() {
    for payload in [
        "",
        "null",
        "[]",
        "{}",
        r#"{"input":null}"#,
        r#"{"input":7}"#,
        r#"{"input":{}}"#,
        r#"{"input":["text"]}"#,
        r#"{"input":[{}]}"#,
        r#"{"input":[{"type":"message","content":"a"}]}"#,
        r#"{"input":[{"role":7,"content":"a"}]}"#,
        r#"{"input":[{"role":"user","content":"\x"}]}"#,
        r#"{"input":"a"} trailing"#,
    ] {
        assert!(
            first_turn_prefix_offset(payload.as_bytes()).is_err(),
            "{payload}"
        );
    }
}

#[test]
fn parser_errors_never_include_payload_values() {
    let sentinel = "BODY_CONTENT_SHOULD_NOT_ESCAPE";
    for payload in [
        serde_json::json!(sentinel),
        serde_json::json!({"input": {"text": sentinel}}),
        serde_json::json!({"input": [sentinel]}),
        serde_json::json!({"input": [{"role": [sentinel], "content": "text"}]}),
        serde_json::json!({"input": [{"role": "user", "content": [sentinel]}]}),
        serde_json::json!({"input": [{"role": "user", "content": [{"type": [sentinel], "text": "text"}]}]}),
    ] {
        let bytes = serde_json::to_vec(&payload).unwrap();
        let error = first_turn_prefix_offset(&bytes).expect_err("invalid structure");
        assert!(
            !error.contains(sentinel),
            "parser diagnostic exposed payload content"
        );
    }
}
