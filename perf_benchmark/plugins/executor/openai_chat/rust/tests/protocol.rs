#[path = "../src/decoder.rs"]
mod decoder;
use perf_rusthttp::{Command, Decoder};
#[test]
fn tools_reasoning_usage_and_partial_continuation() {
    let cmd = Command {
        stream: true,
        retain: true,
        ..Default::default()
    };
    let mut decoder = decoder::create(&cmd);
    decoder.feed(br#"{"choices":[{"delta":{"tool_calls":[{"index":1,"id":"b","function":{"name":"foo","arguments":"{"}}]}}]}"#, true).unwrap();
    let (partial, error) = decoder.finish("cancelled");
    assert!(error.is_none());
    assert!(!partial.valid);
    assert!(partial.continuation.is_none());
    decoder.feed("{\"choices\":[{\"delta\":{\"content\":\"好\",\"reasoning_content\":\"想\",\"tool_calls\":[{\"index\":1,\"function\":{\"arguments\":\"}\"}}]},\"finish_reason\":\"tool_calls\"}],\"usage\":{\"completion_tokens\":2,\"prompt_tokens_details\":{\"cached_tokens\":3}}}".as_bytes(), true).unwrap();
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 7);
    assert_eq!(content.usage["cached_tokens"], 3);
    let message = content.continuation.unwrap();
    assert_eq!(message["reasoning_content"], "想");
    assert_eq!(message["tool_calls"][0]["function"]["arguments"], "{}");
}
#[test]
fn incomplete_and_invalid_streams() {
    for body in [
        b"null".as_slice(),
        b"{} garbage",
        b"{secret}",
        br#"{"error":{}}"#,
    ] {
        assert!(decoder::create(&Command::default())
            .feed(body, true)
            .is_err());
    }
    let mut decoder = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    assert!(decoder.finish("succeeded").1.is_some());
    decoder.feed(b"[DONE]", true).unwrap();
    assert!(decoder.finish("succeeded").1.is_some());
}

#[test]
fn legacy_function_and_nonstream_tools_retain_only_live_continuation() {
    for streaming in [true, false] {
        for retain in [true, false] {
            let mut decoder = decoder::create(&Command {
                stream: streaming,
                retain,
                ..Default::default()
            });
            let message = serde_json::json!({"content":"好", "reasoning":"想", "tool_calls":[null, {"id":"a", "function":{"name":"foo","arguments":"{}"}}], "function_call":{"name":"bar","arguments":"{}"}});
            let mut choice = serde_json::json!({"finish_reason":"function_call"});
            choice[if streaming { "delta" } else { "message" }] = message;
            let body = serde_json::to_vec(&serde_json::json!({"choices":[choice]})).unwrap();
            decoder.feed(&body, streaming).unwrap();
            if streaming {
                decoder.feed(b"[DONE]", true).unwrap();
            }
            let (content, error) = decoder.finish("succeeded");
            assert!(error.is_none());
            assert_eq!(content.chars, 12);
            assert_eq!(content.continuation.is_some(), retain);
            if retain {
                let message = content.continuation.unwrap();
                assert_eq!(message["content"], "好");
                assert_eq!(message["reasoning_content"], "想");
                assert_eq!(message["function_call"]["arguments"], "{}");
                assert_eq!(message["tool_calls"][0]["function"]["name"], "foo");
            }
        }
    }
    for body in [
        br#"{"choices":[{"message":null}]}"#.as_slice(),
        br#"{"choices":[]}"#,
    ] {
        assert!(decoder::create(&Command::default())
            .feed(body, false)
            .is_err());
    }
}

fn streamed(body: &[u8]) -> (i64, bool) {
    let mut decoder: Box<dyn Decoder> = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    let (chars, done) = decoder.feed(body, true).unwrap();
    assert!(!done);
    let output = chars > 0 || decoder.take_zero_char_streamed_output();
    assert!(!decoder.take_zero_char_streamed_output());
    (chars, output)
}

#[test]
fn content_free_chunks_are_not_streamed_output() {
    // vLLM #62341 / dcf8158cdc `_choice_has_streamed_output`.
    let silent = [
        br#"{"choices":[{"delta":{"role":"assistant","content":"","reasoning":"","tool_calls":[]}}]}"#.as_slice(),
        br#"{"choices":[{"delta":{"role":"assistant"}}]}"#,
        br#"{"choices":[{"delta":{}}]}"#,
        br#"{"choices":[{"delta":{"content":null}}]}"#,
        br#"{"choices":[{"delta":{"reasoning":""}}]}"#,
        br#"{"choices":[{"delta":{"reasoning_content":""}}]}"#,
        br#"{"choices":[{"delta":{"tool_calls":[]}}]}"#,
        br#"{"choices":[{"delta":{"function_call":{}}}]}"#,
        br#"{"choices":[{"delta":{},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":0}}"#,
    ];
    for body in silent {
        assert_eq!(
            streamed(body),
            (0, false),
            "{}",
            String::from_utf8_lossy(body)
        );
    }
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"content":""}}]}"#),
        (0, true)
    );
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"content":"","reasoning":""}}]}"#),
        (0, true)
    );
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"content":"a"}}]}"#),
        (1, true)
    );
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"reasoning":"think"}}]}"#),
        (5, true)
    );
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"reasoning_content":"more"}}]}"#),
        (4, true)
    );
    // Non-empty tool_calls / function_call are streamed output even with empty text.
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"","arguments":""}}]}}]}"#),
        (0, true)
    );
    assert_eq!(
        streamed(br#"{"choices":[{"delta":{"function_call":{"name":"","arguments":""}}}]}"#),
        (0, true)
    );
}

#[test]
fn tokenless_stream_fails_and_empty_string_tokens_succeed() {
    let mut silent = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    for body in [
        br#"{"choices":[{"delta":{"role":"assistant","content":"","reasoning":"","tool_calls":[]}}]}"#.as_slice(),
        br#"{"choices":[{"delta":{}}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":0}}"#,
    ] {
        let (chars, _) = silent.feed(body, true).unwrap();
        assert_eq!(chars, 0);
        assert!(!silent.take_zero_char_streamed_output());
    }
    silent.feed(b"[DONE]", true).unwrap();
    assert!(silent.finish("succeeded").1.is_some());

    let mut blanks = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    for _ in 0..3 {
        let (chars, _) = blanks
            .feed(br#"{"choices":[{"delta":{"content":""}}]}"#, true)
            .unwrap();
        assert_eq!(chars, 0);
        assert!(blanks.take_zero_char_streamed_output());
    }
    blanks.feed(b"[DONE]", true).unwrap();
    let (content, error) = blanks.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 0);
}

fn feed_output(decoder: &mut dyn Decoder, body: &[u8]) -> (i64, bool) {
    let (chars, done) = decoder.feed(body, true).unwrap();
    assert!(!done);
    let output = chars > 0 || decoder.take_zero_char_streamed_output();
    (chars, output)
}

#[test]
fn reasoning_fields_split_across_deltas_keep_chars() {
    let mut decoder = decoder::create(&Command {
        stream: true,
        retain: true,
        ..Default::default()
    });
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning":"你"}}]}"#.as_bytes(),
        ),
        (1, true)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning":"好"}}]}"#.as_bytes(),
        ),
        (1, true)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning_content":"思"}}]}"#.as_bytes(),
        ),
        (1, true)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning_content":"考"}}]}"#.as_bytes(),
        ),
        (1, true)
    );
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 4);
    assert_eq!(
        content.continuation.unwrap()["reasoning_content"],
        "你好思考"
    );
}

#[test]
fn tool_argument_shards_assemble_and_each_counts_as_output() {
    let mut decoder = decoder::create(&Command {
        stream: true,
        retain: true,
        ..Default::default()
    });
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            br#"{"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call-1","function":{"name":"lookup","arguments":"{\"q\":"}}]}}]}"#
        ),
        (11, true)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            br#"{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\"hi\"}"}}]}}]}"#
        ),
        (5, true)
    );
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 16);
    let message = content.continuation.unwrap();
    assert_eq!(message["tool_calls"][0]["function"]["name"], "lookup");
    assert_eq!(
        message["tool_calls"][0]["function"]["arguments"],
        "{\"q\":\"hi\"}"
    );
}
