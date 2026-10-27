#[path = "../src/decoder.rs"]
mod decoder;
use perf_rusthttp::Command;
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
    assert!(absent.usage.get("server_timing_seen").is_none());
    assert_eq!(absent.usage["completion_tokens"], 1);
    let omitted = finish_completion(&[
        br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"speculative_decoding":{"n":1},"queue_time_ms":null,"time_to_first_token_ms":false}}"#,
    ]);
    assert!(omitted.usage.get("server_timing_seen").is_none());
    let one = finish_completion(&[
        br#"{"choices":[{"index":0,"text":"a","finish_reason":"stop"}]}"#,
        br#"{"choices":[],"usage":{"completion_tokens":1},"metrics":{"time_to_first_token_ms":85.2}}"#,
    ]);
    assert_eq!(one.usage["server_timing_seen"], 1);
    assert!(one.usage.get("server_queue_time_ms_bits").is_none());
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
    assert!(content.usage.get("server_timing_seen").is_none());
    assert_eq!(content.usage["completion_tokens"], 1);
}
