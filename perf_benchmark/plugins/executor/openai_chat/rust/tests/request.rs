use perf_openai_chat::first_turn_prefix_offset;

#[test]
fn selects_first_user_and_preserves_system_and_later_users() {
    let payload = r#"{"messages":[{"role":"system","content":"系统"},{"r\u006fle":"u\u0073er","content":"\u4f60好"},{"role":"user","content":"later"}]}"#.as_bytes();
    let offset = first_turn_prefix_offset(payload, false).unwrap().unwrap();
    assert_eq!(&payload[offset..offset + 6], br"\u4f60");
    let mut marked = payload[..offset].to_vec();
    marked.extend_from_slice(br"[rid:test]\n\n");
    marked.extend_from_slice(&payload[offset..]);
    let parsed: serde_json::Value = serde_json::from_slice(&marked).unwrap();
    assert_eq!(parsed["messages"][0]["content"], "系统");
    assert_eq!(parsed["messages"][1]["content"], "[rid:test]\n\n你好");
    assert_eq!(parsed["messages"][2]["content"], "later");
}

#[test]
fn message_only_selects_first_text_part_including_empty_text() {
    let payload = br#"{"role":"user","content":[{"type":"image_url","image_url":{"url":"data:image/test"}},{"t\u0079pe":"te\u0078t","text":""},{"type":"text","text":"later"}]}"#;
    let offset = first_turn_prefix_offset(payload, true).unwrap().unwrap();
    assert_eq!(payload[offset], b'"');
    assert_eq!(&payload[offset - 8..offset], br#""text":""#);
    assert_eq!(
        first_turn_prefix_offset(br#"{"role":"assistant","content":null}"#, true).unwrap(),
        None
    );
}

#[test]
fn no_user_returns_none_but_first_user_without_text_is_an_error() {
    for payload in [
        r#"{"messages":[]}"#,
        r#"{"messages":[{"role":"system","content":"s"}]}"#,
    ] {
        assert_eq!(
            first_turn_prefix_offset(payload.as_bytes(), false).unwrap(),
            None
        );
    }
    for content in [
        "null",
        "7",
        "{}",
        "[]",
        r#"[{"type":"image_url"}]"#,
        r#"[{"type":"text","text":7},{"type":"text","text":"later"}]"#,
        r#"[{"type":"text"},{"type":"text","text":"later"}]"#,
    ] {
        let payload = format!(
            r#"{{"messages":[{{"role":"user","content":{content}}},{{"role":"user","content":"later"}}]}}"#
        );
        assert!(
            first_turn_prefix_offset(payload.as_bytes(), false).is_err(),
            "{content}"
        );
    }
}

#[test]
fn malformed_objects_and_json_are_rejected() {
    for payload in [
        "",
        "[]",
        "{}",
        r#"{"messages":null}"#,
        r#"{"messages":{}}"#,
        r#"{"messages":[null]}"#,
        r#"{"messages":[{"content":"a"}]}"#,
        r#"{"messages":[{"role":7,"content":"a"}]}"#,
        r#"{"messages":[{"role":"user","role":"assistant","content":"a"}]}"#,
        r#"{"messages":[{"role":"user","content":"\x"}]}"#,
        r#"{"messages":[{"role":"user","content":"a"}]} trailing"#,
    ] {
        assert!(
            first_turn_prefix_offset(payload.as_bytes(), false).is_err(),
            "{payload}"
        );
    }
}

#[test]
fn parser_errors_never_include_payload_values() {
    let sentinel = "BODY_CONTENT_SHOULD_NOT_ESCAPE";
    for (message_only, payload) in [
        (
            false,
            serde_json::json!({"messages": [{"role": "user", "content": [sentinel]}]}),
        ),
        (false, serde_json::json!(sentinel)),
        (false, serde_json::json!({"messages": sentinel})),
        (false, serde_json::json!({"messages": [sentinel]})),
        (
            false,
            serde_json::json!({"messages": [{"role": [sentinel], "content": "text"}]}),
        ),
        (
            false,
            serde_json::json!({"messages": [{"role": "user", "content": [{"type": [sentinel], "text": "text"}]}]}),
        ),
        (true, serde_json::json!(sentinel)),
        (
            true,
            serde_json::json!({"role": [sentinel], "content": "text"}),
        ),
        (
            true,
            serde_json::json!({"role": "user", "content": [sentinel]}),
        ),
    ] {
        let bytes = serde_json::to_vec(&payload).unwrap();
        let error = first_turn_prefix_offset(&bytes, message_only).expect_err("invalid structure");
        assert!(
            !error.contains(sentinel),
            "parser diagnostic exposed payload content"
        );
    }
}
