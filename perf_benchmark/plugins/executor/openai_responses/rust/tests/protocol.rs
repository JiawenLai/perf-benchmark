#[path = "../src/decoder.rs"]
mod decoder;
use perf_rusthttp::{
    sse::Framer, Command, DecodeError, DecodedFrame, OUTPUT_CONTENT, OUTPUT_REASONING,
    OUTPUT_REFUSAL, OUTPUT_TOOL,
};
fn row(frame: DecodedFrame, at: i64) -> Option<[i64; 3]> {
    (frame.output_components != 0).then(|| [at, frame.delta_chars.max(0), frame.output_components])
}
#[test]
fn rejects_invalid_protocol_inputs() {
    let mut command = Command::default();
    command.expectations.insert("count".into(), 2);
    command.expectations.insert("top_n".into(), 2);
    for body in [
        r#"{"type":"response.failed","response":{"status":"completed"}}"#,
        r#"{"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":-1}}}"#,
        r#"{"type":"response.output_text.delta"}"#,
        r#"{"type":"response.reasoning_part.unknown"}"#,
        r#"{"type":"unknown"}"#,
        r#"{"type":"response.output_text.delta","type":"response.output_text.delta","delta":"answer"}"#,
        r#"{"type":"response.output_text.delta","delta":null,"delta":"answer"}"#,
        r#"{"type":"response.completed","response":null,"response":{"status":"completed"}}"#,
        r#"{"type":"response.completed","response":{"status":"completed","output":[{"type":"message","content":null,"content":[]}]}}"#,
        r#"{"type":"response.completed","response":{"status":"completed","output":[{"type":null,"type":"message","content":[]}]}}"#,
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

#[test]
fn vllm_reasoning_stream_preserves_text_and_usage_facts() {
    // vLLM responses/streaming_events.py emits this sequence from
    // emit_simple_reasoning_open/delta/done (and emit_reasoning_delta/done_events).
    let reasoning_events = serde_json::json!([
        {
            "type": "response.output_item.added", "sequence_number": 1,
            "output_index": 0,
            "item": {"type": "reasoning", "id": "reasoning-1", "summary": [], "status": "in_progress"}
        },
        {
            "type": "response.reasoning_part.added", "sequence_number": 2,
            "output_index": 0, "item_id": "reasoning-1", "content_index": 0,
            "part": {"type": "reasoning_text", "text": ""}
        },
        {
            "type": "response.reasoning_text.delta", "sequence_number": 3,
            "output_index": 0, "item_id": "reasoning-1", "content_index": 0,
            "delta": "Let me think."
        },
        {
            "type": "response.reasoning_text.done", "sequence_number": 4,
            "output_index": 0, "item_id": "reasoning-1", "content_index": 0,
            "text": "Let me think."
        },
        {
            "type": "response.reasoning_part.done", "sequence_number": 5,
            "output_index": 0, "item_id": "reasoning-1", "content_index": 0,
            "part": {"type": "reasoning_text", "text": "Let me think."}
        },
        {
            "type": "response.output_item.done", "sequence_number": 6,
            "output_index": 0,
            "item": {
                "type": "reasoning", "id": "reasoning-1", "summary": [], "status": "completed",
                "content": [{"type": "reasoning_text", "text": "Let me think."}]
            }
        }
    ]);
    let mut decoder = decoder::create(&Command::default());
    let mut reasoning_samples = 0;
    for event in reasoning_events.as_array().unwrap() {
        let frame = decoder.feed(event.to_string().as_bytes(), true).unwrap();
        assert!(!frame.completed);
        if event["type"] == "response.reasoning_text.delta" {
            assert_eq!(frame, decoder::frame(OUTPUT_REASONING, 13, false));
            assert!(row(frame, 1).is_some());
            reasoning_samples += 1;
        } else {
            assert_eq!(frame, decoder::frame(0, 0, false));
            assert!(row(frame, 1).is_none());
        }
    }
    assert!(reasoning_samples >= 1);
    assert_eq!(
        decoder
            .feed(
                br#"{"type":"response.output_text.delta","delta":"42"}"#,
                true,
            )
            .unwrap(),
        decoder::frame(OUTPUT_CONTENT, 2, false)
    );
    // Full-text snapshots must not add another sample or more characters.
    assert_eq!(
        decoder
            .feed(br#"{"type":"response.output_text.done","text":"42"}"#, true,)
            .unwrap(),
        decoder::frame(0, 0, false)
    );
    assert_eq!(
        decoder
            .feed(
                br#"{"type":"response.completed","response":{"status":"completed","output":[{"type":"reasoning","summary":[]},{"type":"message","content":[{"type":"output_text","text":"42"}]}],"usage":{"input_tokens":10,"output_tokens":7,"total_tokens":17}}}"#,
                true,
            )
            .unwrap(),
        decoder::frame(0, 0, true)
    );
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.kind, "text");
    assert_eq!(content.chars, 2);
    assert_eq!(content.finish, "completed");
    assert_eq!(content.usage["prompt_tokens"], 10);
    assert_eq!(content.usage["completion_tokens"], 7);
    assert_eq!(content.usage["total_tokens"], 17);
}

#[test]
fn reasoning_tool_and_refusal_deltas_are_samples_without_double_counting() {
    let mut decoder = decoder::create(&Command::default());
    assert_eq!(
        decoder
            .feed(
                br#"{"type":"response.reasoning_text.delta","delta":""}"#,
                true
            )
            .unwrap(),
        decoder::frame(OUTPUT_REASONING, 0, false)
    );
    assert_eq!(
        decoder
            .feed(
                br#"{"type":"response.function_call_arguments.delta","delta":"{}"}"#,
                true,
            )
            .unwrap(),
        decoder::frame(OUTPUT_TOOL, 2, false)
    );
    assert_eq!(
        decoder
            .feed(
                br#"{"type":"response.function_call_arguments.delta","delta":""}"#,
                true
            )
            .unwrap(),
        decoder::frame(OUTPUT_TOOL, 0, false)
    );
    assert_eq!(
        decoder
            .feed(br#"{"type":"response.refusal.delta","delta":"no"}"#, true)
            .unwrap(),
        decoder::frame(OUTPUT_REFUSAL, 2, false)
    );
    for kind in [
        "response.reasoning_text.done",
        "response.function_call_arguments.done",
        "response.refusal.done",
        "response.reasoning_summary_text.delta",
        "response.created",
    ] {
        let body = format!(r#"{{"type":"{kind}","delta":"full text","text":"full text"}}"#);
        let frame = decoder.feed(body.as_bytes(), true).unwrap();
        assert_eq!(frame.output_components, 0, "{kind}");
        assert!(row(frame, 1).is_none(), "{kind}");
    }
    let mut framer = Framer::default();
    let events: Vec<_> = b": ping\n\n"
        .iter()
        .filter_map(|byte| framer.push(*byte).unwrap())
        .collect();
    assert!(events.is_empty());
    let (content, _) = decoder.finish("cancelled");
    assert_eq!(content.chars, 0);
}

fn reasoning_stream_sample() -> Vec<serde_json::Value> {
    serde_json::from_str(include_str!(
        "../../../../../../examples/protocol/samples/responses-reasoning-stream.json"
    ))
    .unwrap()
}

fn feed_sse(
    decoder: &mut dyn perf_rusthttp::Decoder,
    events: &[serde_json::Value],
) -> Vec<DecodedFrame> {
    let mut bytes = Vec::new();
    for event in events {
        bytes.extend_from_slice(b"data: ");
        bytes.extend(serde_json::to_vec(event).unwrap());
        bytes.extend_from_slice(b"\n\n");
    }
    let mut framer = Framer::default();
    let mut frames = Vec::new();
    for byte in bytes {
        if let Some(payload) = framer.push(byte).unwrap() {
            frames.push(decoder.feed(payload.as_bytes(), true).unwrap());
        }
    }
    frames
}

#[test]
fn responses_reasoning_stream_golden_smoke() {
    // Offline golden from examples/protocol/samples/responses-reasoning-stream.json,
    // replayed as SSE data frames into the Rust openai-responses decoder.
    // Aligned with vLLM #59489: reasoning deltas are timing samples (including ""),
    // done/snapshot events do not add samples, and finish("succeeded") without
    // response.completed / response.incomplete is Incomplete.
    let events = reasoning_stream_sample();
    assert!(events.len() > 1);
    assert_eq!(events.last().unwrap()["type"], "response.completed");
    let mut decoder = decoder::create(&Command::default());
    let frames = feed_sse(&mut *decoder, &events);
    assert_eq!(frames.len(), events.len());
    let mut reasoning = 0;
    let mut content = 0;
    for (event, frame) in events.iter().zip(&frames) {
        match event["type"].as_str().unwrap() {
            "response.reasoning_text.delta" => {
                let chars = event["delta"].as_str().unwrap().chars().count() as i64;
                assert_eq!(*frame, decoder::frame(OUTPUT_REASONING, chars, false));
                assert_eq!(row(*frame, 1), Some([1, chars, OUTPUT_REASONING]));
                reasoning += 1;
            }
            "response.output_text.delta" => {
                let chars = event["delta"].as_str().unwrap().chars().count() as i64;
                assert_eq!(*frame, decoder::frame(OUTPUT_CONTENT, chars, false));
                assert_eq!(row(*frame, 1), Some([1, chars, OUTPUT_CONTENT]));
                content += 1;
            }
            "response.completed" => {
                assert_eq!(*frame, decoder::frame(0, 0, true));
                assert!(row(*frame, 1).is_none());
            }
            _ => {
                assert_eq!(*frame, decoder::frame(0, 0, false), "{}", event["type"]);
                assert!(row(*frame, 1).is_none(), "{}", event["type"]);
            }
        }
    }
    assert!(reasoning >= 1 && content >= 1);
    let (body, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(body.chars, 2);
    assert_eq!(body.finish, "completed");
    assert_eq!(body.usage["prompt_tokens"], 11);
    assert_eq!(body.usage["completion_tokens"], 8);
    assert_eq!(body.usage["total_tokens"], 19);
    assert_eq!(body.usage["cached_tokens"], 0);

    let mut open = decoder::create(&Command::default());
    let partial: Vec<_> = events
        .iter()
        .filter(|event| event["type"] != "response.completed")
        .cloned()
        .collect();
    for frame in feed_sse(&mut *open, &partial) {
        assert!(!frame.completed);
    }
    assert!(matches!(
        open.finish("succeeded").1,
        Some(DecodeError::Incomplete)
    ));

    let mut empty = decoder::create(&Command::default());
    assert_eq!(
        empty
            .feed(
                br#"{"type":"response.reasoning_text.delta","delta":""}"#,
                true
            )
            .unwrap(),
        decoder::frame(OUTPUT_REASONING, 0, false)
    );
    assert_eq!(
        empty
            .feed(
                br#"{"type":"response.reasoning_text.done","text":"Let me think."}"#,
                true,
            )
            .unwrap(),
        decoder::frame(0, 0, false)
    );
    assert!(matches!(
        empty
            .feed(
                br#"{"type":"response.incomplete","response":{"status":"incomplete"}}"#,
                true,
            )
            .unwrap_err(),
        DecodeError::ResponseIncomplete
    ));
}

#[test]
fn budget_terminal_preserves_semantic_facts_in_stream_and_non_stream() {
    for stream in [false, true] {
        let response = serde_json::json!({
            "status": "incomplete", "error": null,
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [{"type": "reasoning"}],
            "usage": {"input_tokens": 75, "output_tokens": 30, "total_tokens": 105,
                      "input_tokens_details": {"cached_tokens": 0}},
        });
        let body = if stream {
            serde_json::json!({"type": "response.incomplete", "response": response})
        } else {
            response
        };
        let mut decoder = decoder::create(&Command::default());
        let frame = decoder
            .feed(&serde_json::to_vec(&body).unwrap(), stream)
            .unwrap();
        assert!(frame.completed);
        let (content, error) = decoder.finish("succeeded");
        assert!(error.is_none());
        assert_eq!(content.finish, "incomplete");
        assert_eq!(
            content.incomplete_reason.as_deref(),
            Some("max_output_tokens")
        );
        assert_eq!(content.response_error, Some(false));
        assert_eq!(content.response_error_code, None);
        assert_eq!(content.usage.get("completion_tokens"), Some(&30));
        assert_eq!(content.usage.get("cached_tokens"), Some(&0));
        assert_eq!(content.kind, "non_text");
        assert_eq!(content.chars, 0);
    }
}

#[test]
fn vllm_completed_budget_terminal_succeeds_without_equating_missing_error() {
    // Documented vLLM shape: response.completed wraps status=incomplete,
    // reason=max_output_tokens, and error is absent (not explicit null).
    // Explicit null on that same wrapper is also the budget terminal, but the
    // stored response_error stays distinct. Missing usage is not filled in.
    for (error, reported, usage, expected) in [
        (
            None,
            None,
            serde_json::json!({"input_tokens": 75, "output_tokens": 32, "total_tokens": 107,
                "input_tokens_details": {"cached_tokens": 0}}),
            vec![
                ("prompt_tokens", 75),
                ("completion_tokens", 32),
                ("total_tokens", 107),
                ("cached_tokens", 0),
            ],
        ),
        (
            Some(serde_json::Value::Null),
            Some(false),
            serde_json::json!({"output_tokens": 32}),
            vec![("completion_tokens", 32)],
        ),
        (
            None,
            None,
            serde_json::json!({"input_tokens": 0, "output_tokens": 0}),
            vec![("prompt_tokens", 0), ("completion_tokens", 0)],
        ),
        (None, None, serde_json::json!({}), vec![]),
        (None, None, serde_json::Value::Null, vec![]),
    ] {
        let mut response = serde_json::json!({
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [{"type": "reasoning"}],
            "usage": usage,
        });
        if let Some(error) = error {
            response["error"] = error;
        }
        let mut decoder = decoder::create(&Command::default());
        for _ in 0..32 {
            let frame = decoder
                .feed(
                    br#"{"type":"response.reasoning_text.delta","delta":"r"}"#,
                    true,
                )
                .unwrap();
            assert_eq!(frame, decoder::frame(OUTPUT_REASONING, 1, false));
        }
        let terminal = serde_json::json!({"type": "response.completed", "response": response});
        let frame = decoder
            .feed(&serde_json::to_vec(&terminal).unwrap(), true)
            .unwrap();
        assert_eq!(frame, decoder::frame(0, 0, true));
        let (content, finish_error) = decoder.finish("succeeded");
        assert!(finish_error.is_none());
        assert_eq!(content.finish, "incomplete");
        assert_eq!(
            content.incomplete_reason.as_deref(),
            Some("max_output_tokens")
        );
        assert_eq!(content.response_error, reported);
        assert_eq!(content.response_error_code, None);
        assert_eq!(content.usage.len(), expected.len());
        for (key, value) in expected {
            assert_eq!(content.usage.get(key).copied(), Some(value));
        }
        assert_eq!(content.kind, "non_text");
        assert_eq!(content.chars, 0);
    }
    // The aligned incomplete event still requires explicit null. Omitting error
    // is not rewritten into a budget success.
    let mut aligned = decoder::create(&Command::default());
    let terminal = serde_json::json!({
        "type": "response.incomplete",
        "response": {
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "usage": {"input_tokens": 75, "output_tokens": 32, "total_tokens": 107,
                      "input_tokens_details": {"cached_tokens": 0}},
        },
    });
    assert!(matches!(
        aligned.feed(&serde_json::to_vec(&terminal).unwrap(), true),
        Err(DecodeError::ResponseIncomplete)
    ));
    let (content, _) = aligned.finish("failed");
    assert_eq!(content.response_error, None);
    assert_eq!(content.usage.get("prompt_tokens"), Some(&75));
    assert_eq!(content.usage.get("completion_tokens"), Some(&32));
    assert_eq!(content.usage.get("cached_tokens"), Some(&0));
}

#[test]
fn true_event_status_contradictions_remain_protocol_errors() {
    let snapshot = serde_json::json!([{
        "type": "message",
        "content": [{"type": "output_text", "text": "terminal snapshot must not become a sample"}],
    }]);
    for (terminal, reported, code, prompt, completion) in [
        (
            serde_json::json!({
                "type": "response.completed",
                "response": {
                    "status": "incomplete", "error": null,
                    "incomplete_details": {"reason": "content_filter"},
                    "usage": {"output_tokens": 30}, "output": snapshot.clone(),
                },
            }),
            Some(false),
            None,
            None,
            Some(30),
        ),
        (
            serde_json::json!({
                "type": "response.completed",
                "response": {
                    "status": "incomplete", "error": null,
                    "incomplete_details": {"reason": "other"},
                    "usage": {"output_tokens": 30},
                },
            }),
            Some(false),
            None,
            None,
            Some(30),
        ),
        (
            serde_json::json!({
                "type": "response.completed",
                "response": {"status": "incomplete", "error": null, "usage": {"output_tokens": 30}},
            }),
            Some(false),
            None,
            None,
            Some(30),
        ),
        (
            serde_json::json!({
                "type": "response.completed",
                "response": {"status": "failed", "error": null, "usage": {"output_tokens": 30}},
            }),
            Some(false),
            None,
            None,
            Some(30),
        ),
        (
            serde_json::json!({
                "type": "response.incomplete",
                "response": {"status": "completed", "error": null, "usage": {"output_tokens": 30}},
            }),
            Some(false),
            None,
            None,
            Some(30),
        ),
        (
            serde_json::json!({
                "type": "response.failed",
                "response": {
                    "status": "incomplete", "error": null,
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "usage": {"input_tokens": 75, "output_tokens": 32, "total_tokens": 107,
                              "input_tokens_details": {"cached_tokens": 0}},
                },
            }),
            Some(false),
            None,
            Some(75),
            Some(32),
        ),
        (
            serde_json::json!({
                "type": "response.completed",
                "response": {
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "error": {"code": "server_error", "message": "do not retain this"},
                    "usage": {"input_tokens": 75, "output_tokens": 32, "total_tokens": 107,
                              "input_tokens_details": {"cached_tokens": 0}},
                    "output": snapshot.clone(),
                },
            }),
            Some(true),
            Some("server_error"),
            Some(75),
            Some(32),
        ),
        (
            serde_json::json!({
                "type": "response.completed",
                "response": {
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "usage": {"input_tokens": -1},
                    "output": snapshot,
                },
            }),
            None,
            None,
            None,
            None,
        ),
    ] {
        let mut decoder = decoder::create(&Command::default());
        assert!(matches!(
            decoder.feed(&serde_json::to_vec(&terminal).unwrap(), true),
            Err(DecodeError::Protocol)
        ));
        let (content, error) = decoder.finish("failed");
        assert!(error.is_none(), "{terminal}");
        assert_eq!(content.response_error, reported, "{terminal}");
        assert_eq!(content.response_error_code.as_deref(), code, "{terminal}");
        assert_eq!(
            content.usage.get("prompt_tokens").copied(),
            prompt,
            "{terminal}"
        );
        assert_eq!(
            content.usage.get("completion_tokens").copied(),
            completion,
            "{terminal}"
        );
        assert_eq!(content.kind, "non_text", "{terminal}");
        assert_eq!(content.chars, 0, "{terminal}");
        assert_ne!(
            content.response_error_code.as_deref(),
            Some("do not retain this")
        );
        if prompt == Some(75) {
            assert_eq!(
                content.usage.get("total_tokens").copied(),
                Some(107),
                "{terminal}"
            );
            assert_eq!(
                content.usage.get("cached_tokens").copied(),
                Some(0),
                "{terminal}"
            );
        }
    }
}

#[test]
fn contradictory_terminal_does_not_invent_usage_or_sample_full_output() {
    for (usage, observed_zero) in [
        (serde_json::Value::Null, false),
        (serde_json::json!({}), false),
        (
            serde_json::json!({"input_tokens": 0, "output_tokens": 0}),
            true,
        ),
        (serde_json::json!({"input_tokens": -1}), false),
    ] {
        let mut decoder = decoder::create(&Command::default());
        let response = serde_json::json!({
            "type": "response.failed", "response": {
                "status": "completed", "error": null, "usage": usage,
                "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": "terminal snapshot must not become a sample"}
                ]}],
            }
        });
        assert!(matches!(
            decoder.feed(&serde_json::to_vec(&response).unwrap(), true),
            Err(DecodeError::Protocol)
        ));
        let (content, error) = decoder.finish("failed");
        assert!(error.is_none());
        assert_eq!(content.finish, "completed");
        assert_eq!(content.response_error, Some(false));
        assert_eq!(
            content.usage.get("prompt_tokens"),
            observed_zero.then_some(&0)
        );
        assert_eq!(
            content.usage.get("completion_tokens"),
            observed_zero.then_some(&0)
        );
        assert_eq!(content.usage.len(), if observed_zero { 2 } else { 0 });
        assert_eq!(content.kind, "non_text");
        assert_eq!(content.chars, 0);
    }
}

#[test]
fn other_incomplete_and_failed_are_distinct_from_truncated_transport() {
    for (status, reason, error_present, error_nonnull, expected) in [
        (
            "incomplete",
            Some("content_filter"),
            true,
            false,
            "incomplete",
        ),
        ("incomplete", Some("unknown"), true, false, "incomplete"),
        ("incomplete", None, true, false, "incomplete"),
        (
            "incomplete",
            Some("max_output_tokens"),
            false,
            false,
            "incomplete",
        ),
        (
            "incomplete",
            Some("max_output_tokens"),
            true,
            true,
            "failed",
        ),
        ("failed", None, true, false, "failed"),
        ("completed", None, true, true, "failed"),
        ("unknown", None, true, false, "protocol"),
    ] {
        let mut response = serde_json::json!({"status": status, "usage": {"output_tokens": 30}});
        if let Some(reason) = reason {
            response["incomplete_details"] = serde_json::json!({"reason": reason});
        }
        if error_present {
            response["error"] = if error_nonnull {
                serde_json::json!({"code": "server_error", "message": "do not retain this"})
            } else {
                serde_json::Value::Null
            };
        }
        let mut decoder = decoder::create(&Command::default());
        let error = decoder
            .feed(&serde_json::to_vec(&response).unwrap(), false)
            .unwrap_err();
        assert!(
            match expected {
                "incomplete" => matches!(error, DecodeError::ResponseIncomplete),
                "failed" => matches!(error, DecodeError::ResponseFailed),
                "protocol" => matches!(error, DecodeError::Protocol),
                _ => false,
            },
            "wrong classification for {response}"
        );
        let (content, _) = decoder.finish("failed");
        assert_eq!(content.finish, status);
        assert_eq!(content.incomplete_reason.as_deref(), reason);
        assert_eq!(
            content.response_error,
            error_present.then_some(error_nonnull)
        );
        assert_eq!(
            content.response_error_code.as_deref(),
            error_nonnull.then_some("server_error")
        );
        assert_eq!(content.usage.get("completion_tokens"), Some(&30));
    }
    let mut decoder = decoder::create(&Command::default());
    assert!(matches!(
        decoder.finish("succeeded").1,
        Some(DecodeError::Incomplete)
    ));
}
