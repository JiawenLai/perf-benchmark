#[path = "../src/decoder.rs"]
mod decoder;
use perf_rusthttp::{Command, DecodeError, OUTPUT_CONTENT};
#[test]
fn rejects_invalid_protocol_inputs() {
    let mut command = Command::default();
    command.expectations.insert("count".into(), 2);
    command.expectations.insert("top_n".into(), 2);
    for body in [
        r#"{"error":{}}"#,
        r#"{"choices":[{"index":1,"text":"x"}]}"#,
        r#"{"usage":{"completion_tokens":-1}}"#,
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
fn null_usage_is_unknown_and_explicit_error_is_failure() {
    let mut decoder = decoder::create(&Command::default());
    decoder
        .feed(
            br#"{"choices":[{"index":null,"text":"x","finish_reason":"length"}],"usage":null}"#,
            false,
        )
        .unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert!(content.usage.is_empty());
    assert!(decoder
        .feed(br#"{"choices":[{"text":"x"}],"error":null}"#, false)
        .is_err());
}

#[test]
fn cached_usage_and_fixed_length_are_validated() {
    for (tokens, cached, reason, valid) in [
        (2, 1, "length", true),
        (1, 1, "length", false),
        (2, -1, "length", false),
        (2, 1, "unknown", false),
    ] {
        let mut cmd = Command::default();
        cmd.expectations.insert("output_tokens".into(), 2);
        let mut decoder = decoder::create(&cmd);
        let body = serde_json::to_vec(&serde_json::json!({"choices":[{"text":"好", "finish_reason":reason}], "usage":{"completion_tokens":tokens, "prompt_tokens_details":{"cached_tokens":cached}}})).unwrap();
        let feed = decoder.feed(&body, false);
        let (content, error) = decoder.finish("succeeded");
        assert_eq!(feed.is_ok() && error.is_none(), valid);
        if valid {
            assert_eq!(content.usage["cached_tokens"], 1);
        }
    }
}

fn finish_completion(chunks: &[&[u8]]) -> perf_rusthttp::Content {
    let mut decoder = decoder::create(&Command::default());
    for chunk in chunks {
        decoder.feed(chunk, true).unwrap();
    }
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    content
}

#[test]
fn final_usage_chunk_extracts_server_metrics_and_omits_them_when_absent() {
    let present = finish_completion(&[
        br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":1},"metrics":{"queue_time_ms":12.5,"time_to_first_token_ms":0}}"#,
    ]);
    assert_eq!(present.usage["prompt_tokens"], 4);
    assert_eq!(present.usage["completion_tokens"], 1);
    assert_eq!(present.usage["server_timing_seen"], 1);
    assert_eq!(
        present.usage["server_queue_time_ms_bits"],
        12.5f64.to_bits() as i64
    );
    assert_eq!(
        present.usage["server_ttft_ms_bits"],
        0.0f64.to_bits() as i64
    );
    let absent = finish_completion(&[
        br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":1}}"#,
    ]);
    assert!(!absent.usage.contains_key("server_timing_seen"));
    assert_eq!(absent.usage["completion_tokens"], 1);
    let omitted = finish_completion(&[
        br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"speculative_decoding":{"n":1},"queue_time_ms":null,"time_to_first_token_ms":false}}"#,
    ]);
    assert!(!omitted.usage.contains_key("server_timing_seen"));
    let one = finish_completion(&[
        br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"time_to_first_token_ms":85.2}}"#,
    ]);
    assert_eq!(one.usage["server_timing_seen"], 1);
    assert!(!one.usage.contains_key("server_queue_time_ms_bits"));
    assert_eq!(one.usage["server_ttft_ms_bits"], 85.2f64.to_bits() as i64);
}

#[test]
fn bad_metrics_shape_does_not_fail_a_completed_completion() {
    let mut decoder = decoder::create(&Command::default());
    decoder
        .feed(
            br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}],"usage":{"completion_tokens":1},"metrics":1}"#,
            false,
        )
        .unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert!(!content.usage.contains_key("server_timing_seen"));
    assert_eq!(content.usage["completion_tokens"], 1);
}

#[test]
fn complete_empty_stream_preserves_usage_without_inventing_output() {
    for reason in ["stop", "length", "content_filter"] {
        let mut command = Command {
            stream: true,
            ..Default::default()
        };
        command.expectations.insert("output_tokens".into(), 532);
        let mut decoder = decoder::create(&command);
        let progress = decoder
            .feed(
                br#"{"choices":[{"index":0,"text":"","finish_reason":null}]}"#,
                true,
            )
            .unwrap();
        assert_eq!(progress.output_components, 0);
        assert_eq!(progress.delta_chars, 0);
        assert!(!progress.completed);
        let finish =
            format!(r#"{{"choices":[{{"index":0,"text":"","finish_reason":"{reason}"}}]}}"#);
        let final_choice = decoder.feed(finish.as_bytes(), true).unwrap();
        assert_eq!(final_choice.output_components, 0);
        assert_eq!(final_choice.delta_chars, 0);
        let usage = decoder
            .feed(
                br#"{"choices":[],"usage":{"prompt_tokens":791,"completion_tokens":532,"total_tokens":1323}}"#,
                true,
            )
            .unwrap();
        assert_eq!(usage.output_components, 0);
        let done = decoder.feed(b"[DONE]", true).unwrap();
        assert!(done.completed);
        assert_eq!(done.output_components, 0);
        let (content, error) = decoder.finish("succeeded");
        assert!(error.is_none(), "complete empty stream failed: {error:?}");
        assert_eq!(content.chars, 0);
        assert_eq!(content.usage["completion_tokens"], 532);
        assert_eq!(content.finish, reason);
    }
}

#[test]
fn empty_stream_requires_done_and_finish() {
    for (finish, done) in [(true, false), (false, true)] {
        let command = Command {
            stream: true,
            ..Default::default()
        };
        let mut decoder = decoder::create(&command);
        decoder.feed(br#"{"choices":[{"text":""}]}"#, true).unwrap();
        if finish {
            decoder
                .feed(
                    br#"{"choices":[{"text":"","finish_reason":"length"}]}"#,
                    true,
                )
                .unwrap();
        }
        if done {
            decoder.feed(b"[DONE]", true).unwrap();
        }
        assert!(matches!(
            decoder.finish("succeeded").1,
            Some(DecodeError::Incomplete)
        ));
    }
}

#[test]
fn empty_choices_and_usage_only_cannot_complete_a_response() {
    for body in [
        br#"{"choices":[]}"#.as_slice(),
        br#"{"choices":[],"usage":{"completion_tokens":532}}"#.as_slice(),
    ] {
        let command = Command {
            stream: true,
            ..Default::default()
        };
        let mut decoder = decoder::create(&command);
        let output = decoder.feed(body, true).unwrap();
        assert_eq!(output.output_components, 0);
        decoder.feed(b"[DONE]", true).unwrap();
        assert!(matches!(
            decoder.finish("succeeded").1,
            Some(DecodeError::Incomplete)
        ));
    }
}

#[test]
fn complete_empty_stream_still_requires_exact_usage() {
    for usage in [
        "{}",
        r#"{"completion_tokens":531}"#,
        r#"{"completion_tokens":533}"#,
    ] {
        let mut command = Command {
            stream: true,
            ..Default::default()
        };
        command.expectations.insert("output_tokens".into(), 532);
        let mut decoder = decoder::create(&command);
        decoder
            .feed(
                br#"{"choices":[{"text":"","finish_reason":"length"}]}"#,
                true,
            )
            .unwrap();
        let summary = format!(r#"{{"choices":[],"usage":{usage}}}"#);
        decoder.feed(summary.as_bytes(), true).unwrap();
        decoder.feed(b"[DONE]", true).unwrap();
        assert!(
            matches!(decoder.finish("succeeded").1, Some(DecodeError::Protocol)),
            "complete empty response accepted missing or mismatched usage {usage}"
        );
    }
}

#[test]
fn missing_or_invalid_completion_text_is_protocol_failure() {
    for body in [
        r#"{"choices":[{"finish_reason":"length"}]}"#,
        r#"{"choices":[{"text":null,"finish_reason":"length"}]}"#,
        r#"{"choices":[{"text":7,"finish_reason":"length"}]}"#,
        r#"{"choices":[{"text":true,"finish_reason":"length"}]}"#,
        r#"{"choices":[{"text":[],"finish_reason":"length"}]}"#,
        r#"{"choices":[{"text":{},"finish_reason":"length"}]}"#,
    ] {
        let mut decoder = decoder::create(&Command::default());
        assert!(matches!(
            decoder.feed(body.as_bytes(), true),
            Err(DecodeError::Protocol)
        ));
    }
}

#[test]
fn visible_stream_output_retains_its_content_component() {
    let command = Command {
        stream: true,
        ..Default::default()
    };
    let mut decoder = decoder::create(&command);
    let output = decoder
        .feed(
            br#"{"choices":[{"text":"x","finish_reason":"stop"}]}"#,
            true,
        )
        .unwrap();
    assert_eq!(output.output_components, OUTPUT_CONTENT);
    assert_eq!(output.delta_chars, 1);
    decoder.feed(b"[DONE]", true).unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 1);
}

#[test]
fn non_stream_empty_text_with_terminal_and_usage_is_already_successful() {
    let mut command = Command::default();
    command.expectations.insert("output_tokens".into(), 2);
    let mut decoder = decoder::create(&command);
    let output = decoder
        .feed(
            br#"{"choices":[{"text":"","finish_reason":"length"}],"usage":{"completion_tokens":2}}"#,
            false,
        )
        .unwrap();
    assert!(output.completed);
    assert_eq!(output.output_components, 0);
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.chars, 0);
    assert_eq!(content.usage["completion_tokens"], 2);
}
