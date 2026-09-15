#[path = "../src/decoder.rs"]
mod decoder;
use perf_rustprocess::Command;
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
