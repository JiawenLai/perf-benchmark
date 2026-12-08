#[path = "../src/decoder.rs"]
mod decoder;
use perf_rusthttp::{
    sse::Framer, Command, DecodedFrame, Decoder, OUTPUT_CONTENT, OUTPUT_REASONING, OUTPUT_TOOL,
};
fn row(frame: DecodedFrame, at: i64) -> Option<[i64; 3]> {
    (frame.output_components != 0).then(|| [at, frame.delta_chars.max(0), frame.output_components])
}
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

fn streamed(body: &[u8]) -> DecodedFrame {
    let mut decoder: Box<dyn Decoder> = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    let frame = decoder.feed(body, true).unwrap();
    assert!(!frame.completed);
    assert_eq!(row(frame, 7).is_some(), frame.output_components != 0);
    frame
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
        let frame = streamed(body);
        assert_eq!(frame.delta_chars, 0, "{}", String::from_utf8_lossy(body));
        assert_eq!(
            frame.output_components,
            0,
            "{}",
            String::from_utf8_lossy(body)
        );
        assert!(row(frame, 1).is_none());
    }
    let empty = streamed(br#"{"choices":[{"delta":{"content":""}}]}"#);
    assert_eq!(empty.delta_chars, 0);
    assert_eq!(empty.output_components, OUTPUT_CONTENT);
    let blank_with_reasoning =
        streamed(br#"{"choices":[{"delta":{"content":"","reasoning":""}}]}"#);
    assert_eq!(blank_with_reasoning.delta_chars, 0);
    assert_eq!(blank_with_reasoning.output_components, OUTPUT_CONTENT);
    let text = streamed(br#"{"choices":[{"delta":{"content":"a"}}]}"#);
    assert_eq!(text.delta_chars, 1);
    assert_eq!(text.output_components, OUTPUT_CONTENT);
    let reasoning = streamed(br#"{"choices":[{"delta":{"reasoning":"think"}}]}"#);
    assert_eq!(reasoning.delta_chars, 5);
    assert_eq!(reasoning.output_components, OUTPUT_REASONING);
    let reasoning_content = streamed(br#"{"choices":[{"delta":{"reasoning_content":"more"}}]}"#);
    assert_eq!(reasoning_content.delta_chars, 4);
    assert_eq!(reasoning_content.output_components, OUTPUT_REASONING);
    // Zero-char tool announce is an observable output, not "one token".
    let tool = streamed(br#"{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"","arguments":""}}]}}]}"#);
    assert_eq!(tool.delta_chars, 0);
    assert_eq!(tool.output_components, OUTPUT_TOOL);
    assert_eq!(row(tool, 9), Some([9, 0, OUTPUT_TOOL]));
    let function =
        streamed(br#"{"choices":[{"delta":{"function_call":{"name":"","arguments":""}}}]}"#);
    assert_eq!(function.delta_chars, 0);
    assert_eq!(function.output_components, OUTPUT_TOOL);
}

#[test]
fn empty_stop_completes_without_fabricating_an_output_event() {
    let mut chat = decoder::create(&Command {
        stream: true,
        retain: true,
        ..Default::default()
    });
    for body in [
        br#"{"choices":[{"delta":{"role":"assistant","content":""}}]}"#.as_slice(),
        br#"{"choices":[{"delta":{},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":2}}"#,
        b"[DONE]",
    ] {
        assert_eq!(chat.feed(body, true).unwrap().output_components, 0);
    }
    let (content, error) = chat.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.finish, "stop");
    assert_eq!(content.usage["completion_tokens"], 2);
    assert_eq!(content.chars, 0);
    assert_eq!(content.continuation.unwrap()["content"], "");
}

#[test]
fn empty_chat_requires_a_valid_stop_choice() {
    for body in [
        br#"{"choices":[],"usage":{"completion_tokens":2}}"#.as_slice(),
        br#"{"choices":[{"delta":{},"finish_reason":"tool_calls"}]}"#,
        br#"{"choices":[{"delta":{},"finish_reason":"invalid"}]}"#,
        br#"{"choices":[{"delta":42,"finish_reason":"stop"}]}"#,
        br#"{"choices":[{"delta":{"content":42},"finish_reason":"stop"}]}"#,
        br#"{"choices":[{"finish_reason":"stop"}]}"#,
    ] {
        let mut chat = decoder::create(&Command {
            stream: true,
            ..Default::default()
        });
        chat.feed(body, true).unwrap();
        chat.feed(b"[DONE]", true).unwrap();
        assert!(chat.finish("succeeded").1.is_some());
    }
}

#[test]
fn empty_stop_does_not_hide_malformed_content_in_an_earlier_delta() {
    let mut chat = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    for body in [
        br#"{"choices":[{"delta":{"content":42}}]}"#.as_slice(),
        br#"{"choices":[{"delta":{},"finish_reason":"stop"}]}"#,
        b"[DONE]",
    ] {
        chat.feed(body, true).unwrap();
    }
    assert!(matches!(
        chat.finish("succeeded").1,
        Some(perf_rusthttp::DecodeError::Protocol)
    ));
}

#[test]
fn tokenless_stream_without_finish_fails_and_empty_string_tokens_succeed() {
    let mut silent = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    for body in [
        br#"{"choices":[{"delta":{"role":"assistant","content":"","reasoning":"","tool_calls":[]}}]}"#.as_slice(),
        br#"{"choices":[{"delta":{}}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":0}}"#,
    ] {
        let frame = silent.feed(body, true).unwrap();
        assert_eq!(frame.delta_chars, 0);
        assert_eq!(frame.output_components, 0);
        assert!(row(frame, 1).is_none());
    }
    silent.feed(b"[DONE]", true).unwrap();
    assert!(silent.finish("succeeded").1.is_some());

    let mut blanks = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    for _ in 0..3 {
        let frame = blanks
            .feed(br#"{"choices":[{"delta":{"content":""}}]}"#, true)
            .unwrap();
        assert_eq!(frame.delta_chars, 0);
        assert_eq!(frame.output_components, OUTPUT_CONTENT);
        assert!(row(frame, 1).is_some());
    }
    blanks.feed(b"[DONE]", true).unwrap();
    let (content, error) = blanks.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 0);
}

fn feed_output(decoder: &mut dyn Decoder, body: &[u8]) -> DecodedFrame {
    let frame = decoder.feed(body, true).unwrap();
    assert!(!frame.completed);
    frame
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
        decoder::frame(OUTPUT_REASONING, 1, false)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning":"好"}}]}"#.as_bytes(),
        ),
        decoder::frame(OUTPUT_REASONING, 1, false)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning_content":"思"}}]}"#.as_bytes(),
        ),
        decoder::frame(OUTPUT_REASONING, 1, false)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            r#"{"choices":[{"delta":{"reasoning_content":"考"}}]}"#.as_bytes(),
        ),
        decoder::frame(OUTPUT_REASONING, 1, false)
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
        decoder::frame(OUTPUT_TOOL, 11, false)
    );
    assert_eq!(
        feed_output(
            decoder.as_mut(),
            br#"{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\"hi\"}"}}]}}]}"#
        ),
        decoder::frame(OUTPUT_TOOL, 5, false)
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

#[test]
fn same_frame_multi_type_is_one_sample() {
    let mixed = streamed(
        br#"{"choices":[{"delta":{"content":"a","reasoning":"bc","tool_calls":[{"index":0,"function":{"name":"","arguments":""}}],"refusal":"no"}}]}"#,
    );
    assert_eq!(mixed.delta_chars, 1 + 2 + 2);
    assert_eq!(
        mixed.output_components,
        OUTPUT_CONTENT | OUTPUT_REASONING | OUTPUT_TOOL | perf_rusthttp::OUTPUT_REFUSAL
    );
    assert_eq!(
        row(mixed, 4).map(|sample| (sample[1], sample[2])),
        Some((5, mixed.output_components))
    );
    let two_choices =
        streamed(br#"{"choices":[{"delta":{"content":"a"}},{"delta":{"reasoning":"b"}}]}"#);
    assert_eq!(two_choices.delta_chars, 2);
    assert_eq!(
        two_choices.output_components,
        OUTPUT_CONTENT | OUTPUT_REASONING
    );
    assert!(row(two_choices, 4).is_some());
}

#[test]
fn http200_sse_in_band_error_fails_before_the_tokenless_gate() {
    // EvalScope #1887 / v1.14. Non-null `error`, or flat `object:"error"`.
    // `error: null` is not this failure. Flat error after output must fail in
    // feed(); the tokenless `!saw_output` finish gate would let that stream succeed.
    let nested =
        br#"{"error":{"message":"engine failed","type":"InternalServerError","code":500}}"#;
    let flat =
        br#"{"object":"error","message":"engine failed","type":"InternalServerError","code":500}"#;
    let token = br#"{"choices":[{"delta":{"content":"partial"}}]}"#;
    let open = || {
        decoder::create(&Command {
            stream: true,
            ..Default::default()
        })
    };
    assert!(open().feed(nested, true).is_err(), "error_first");
    assert!(open().feed(flat, true).is_err(), "flat_error_first");
    let mut null_error = open();
    let frame = null_error
        .feed(
            br#"{"error":null,"choices":[{"delta":{"content":"ok"}}]}"#,
            true,
        )
        .expect("error:null is not an in-band error");
    assert_eq!(frame.output_components, OUTPUT_CONTENT);
    let mut after = open();
    after.feed(token, true).unwrap();
    assert!(after.feed(nested, true).is_err(), "error_after_output");
    let mut flat_after = open();
    flat_after.feed(token, true).unwrap();
    assert!(
        flat_after.feed(flat, true).is_err(),
        "flat object error after output"
    );
    let mut completed = open();
    completed
        .feed(br#"{"choices":[{"delta":{"content":"par"}}]}"#, true)
        .unwrap();
    completed
        .feed(br#"{"choices":[{"delta":{"content":"tial"}}]}"#, true)
        .unwrap();
    completed
        .feed(
            br#"{"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2}}"#,
            true,
        )
        .unwrap();
    completed.feed(b"[DONE]", true).unwrap();
    let (content, error) = completed.finish("succeeded");
    assert!(error.is_none(), "completed");
    assert_eq!(content.chars, 7);
    assert_eq!(content.usage["completion_tokens"], 2);
    assert_eq!(content.usage["prompt_tokens"], 7);
}

#[test]
fn role_usage_and_ping_never_enter_samples() {
    for body in [
        br#"{"choices":[{"delta":{"role":"assistant","content":""}}]}"#.as_slice(),
        br#"{"choices":[],"usage":{"completion_tokens":3}}"#,
        br#"{"choices":[{"delta":{},"finish_reason":"stop"}]}"#,
    ] {
        let frame = streamed(body);
        assert_eq!(frame.output_components, 0);
        assert!(row(frame, 1).is_none());
    }
    let mut framer = Framer::default();
    let events: Vec<_> = b": ping\n\n"
        .iter()
        .filter_map(|byte| framer.push(*byte))
        .collect();
    assert!(events.is_empty());
}

fn finish_chat(chunks: &[&[u8]]) -> perf_rusthttp::Content {
    let mut decoder = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    for chunk in chunks {
        decoder.feed(chunk, true).unwrap();
    }
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    content
}

#[test]
fn final_usage_chunk_extracts_server_queue_and_ttft_without_an_output_event() {
    // vLLM #55809: metrics ride on the final usage chunk. Milliseconds stay
    // as IEEE bits until the metric boundary divides by 1000 into seconds.
    let mut decoder = decoder::create(&Command {
        stream: true,
        ..Default::default()
    });
    let text = decoder
        .feed(
            br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
            true,
        )
        .unwrap();
    assert_eq!(text.output_components, OUTPUT_CONTENT);
    let usage = decoder
        .feed(
            br#"{"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2},"metrics":{"queue_time_ms":12.5,"time_to_first_token_ms":0}}"#,
            true,
        )
        .unwrap();
    assert_eq!(usage.output_components, 0);
    assert_eq!(usage.delta_chars, 0);
    assert!(row(usage, 1).is_none());
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.usage["prompt_tokens"], 7);
    assert_eq!(content.usage["completion_tokens"], 2);
    assert_eq!(content.usage["server_timing_seen"], 1);
    assert_eq!(
        content.usage["server_queue_time_ms_bits"],
        12.5f64.to_bits() as i64
    );
    assert_eq!(
        content.usage["server_ttft_ms_bits"],
        0.0f64.to_bits() as i64
    );
}

#[test]
fn usage_chunk_without_server_metrics_stays_succeeded_and_omits_both() {
    let content = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2}}"#,
    ]);
    assert_eq!(content.usage["prompt_tokens"], 7);
    assert_eq!(content.usage["completion_tokens"], 2);
    assert!(!content.usage.contains_key("server_timing_seen"));
    assert!(!content.usage.contains_key("server_queue_time_ms_bits"));
    assert!(!content.usage.contains_key("server_ttft_ms_bits"));
}

#[test]
fn unavailable_server_metrics_are_omitted_and_one_sided_values_stay_null() {
    let omitted = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"queue_time_ms":null,"time_to_first_token_ms":true,"speculative_decoding":{"n":1}}}"#,
    ]);
    assert!(!omitted.usage.contains_key("server_timing_seen"));
    let strings = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"queue_time_ms":"12.5","time_to_first_token_ms":false}}"#,
    ]);
    assert!(!strings.usage.contains_key("server_timing_seen"));
    let one = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"queue_time_ms":85.2,"time_to_first_token_ms":null}}"#,
    ]);
    assert_eq!(one.usage["server_timing_seen"], 1);
    assert_eq!(
        one.usage["server_queue_time_ms_bits"],
        85.2f64.to_bits() as i64
    );
    assert!(!one.usage.contains_key("server_ttft_ms_bits"));
}

#[test]
fn later_metrics_object_replaces_server_timing_and_null_does_not() {
    let replaced = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"}}]}"#,
        br#"{"choices":[],"metrics":{"queue_time_ms":12.5,"time_to_first_token_ms":3}}"#,
        br#"{"choices":[{"delta":{},"finish_reason":"stop"}],"metrics":{"queue_time_ms":4,"time_to_first_token_ms":1}}"#,
    ]);
    assert_eq!(
        replaced.usage["server_queue_time_ms_bits"],
        4.0f64.to_bits() as i64
    );
    assert_eq!(
        replaced.usage["server_ttft_ms_bits"],
        1.0f64.to_bits() as i64
    );
    let kept = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"metrics":{"queue_time_ms":12.5,"time_to_first_token_ms":8}}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":null}"#,
    ]);
    assert_eq!(
        kept.usage["server_queue_time_ms_bits"],
        12.5f64.to_bits() as i64
    );
    let cleared = finish_chat(&[
        br#"{"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}"#,
        br#"{"choices":[],"metrics":{"queue_time_ms":12.5,"time_to_first_token_ms":8}}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{}}"#,
    ]);
    assert!(!cleared.usage.contains_key("server_timing_seen"));
    assert_eq!(cleared.usage["completion_tokens"], 1);
}

#[test]
fn nonstream_chat_reads_the_same_top_level_metrics_object() {
    let mut decoder = decoder::create(&Command::default());
    decoder
        .feed(
            br#"{"choices":[{"message":{"content":"a"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":1},"metrics":{"queue_time_ms":8,"time_to_first_token_ms":2.5}}"#,
            false,
        )
        .unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.usage["server_timing_seen"], 1);
    assert_eq!(
        content.usage["server_queue_time_ms_bits"],
        8.0f64.to_bits() as i64
    );
    assert_eq!(
        content.usage["server_ttft_ms_bits"],
        2.5f64.to_bits() as i64
    );
}
