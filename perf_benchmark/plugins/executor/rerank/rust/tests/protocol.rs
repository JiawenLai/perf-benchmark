#[path = "../src/decoder.rs"]
mod decoder;
use perf_rusthttp::{Command, DecodedFrame};
#[test]
fn rejects_invalid_protocol_inputs() {
    let mut command = Command::default();
    command.expectations.insert("count".into(), 2);
    command.expectations.insert("top_n".into(), 2);
    for body in [
        r#"{"results":[{"index":0,"relevance_score":0.8},{"index":0,"relevance_score":0.2}]}"#,
        r#"{"results":[{"index":0,"relevance_score":0.1},{"index":1,"relevance_score":0.2}]}"#,
        r#"{"results":[{"index":0,"relevance_score":null},{"index":1,"relevance_score":0.2}]}"#,
        r#"{"results":[{"index":2,"relevance_score":0.8},{"index":1,"relevance_score":0.2}]}"#,
        r#"{"results":[]}"#,
        r#"{"error":{}}"#,
        r#"null"#,
    ] {
        let mut decoder = decoder::create(&command);
        let error = decoder
            .feed(body.as_bytes(), false)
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
fn preserves_only_explicit_non_negative_rerank_usage() {
    let mut command = Command::default();
    command.expectations.insert("count".into(), 1);
    command.expectations.insert("top_n".into(), 1);
    for (usage, expected) in [
        ("", vec![]),
        (r#", "usage":null"#, vec![]),
        (r#", "usage":{}"#, vec![]),
        (
            r#", "usage":{"prompt_tokens":null,"total_tokens":null}"#,
            vec![],
        ),
        (
            r#", "usage":{"prompt_tokens":5,"total_tokens":5,"completion_tokens":2}"#,
            vec![("prompt_tokens", 5), ("total_tokens", 5)],
        ),
        (
            r#", "usage":{"prompt_tokens":0}"#,
            vec![("prompt_tokens", 0)],
        ),
        (r#", "usage":{"total_tokens":7}"#, vec![("total_tokens", 7)]),
    ] {
        let mut decoder = decoder::create(&command);
        let body = format!(r#"{{"results":[{{"index":0,"relevance_score":0.9}}]{usage}}}"#);
        assert_eq!(
            decoder.feed(body.as_bytes(), false).unwrap(),
            DecodedFrame {
                output_components: 0,
                delta_chars: 0,
                completed: true
            }
        );
        let (content, error) = decoder.finish("succeeded");
        assert!(error.is_none());
        assert_eq!(content.kind, "non_text");
        assert_eq!(content.chars, 0);
        assert_eq!(
            content.usage,
            expected
                .into_iter()
                .map(|(key, n)| (key.into(), n))
                .collect()
        );
    }
}

#[test]
fn rejects_invalid_rerank_usage() {
    let mut command = Command::default();
    command.expectations.insert("count".into(), 1);
    command.expectations.insert("top_n".into(), 1);
    for usage in [
        r#"{"prompt_tokens":-1}"#,
        r#"{"total_tokens":-1}"#,
        r#"{"prompt_tokens":1.5}"#,
        r#"{"total_tokens":true}"#,
        r#"{"prompt_tokens":"3"}"#,
        r#"[]"#,
        r#"[3,3]"#,
        r#""invalid""#,
    ] {
        let mut decoder = decoder::create(&command);
        let body =
            format!(r#"{{"results":[{{"index":0,"relevance_score":0.9}}],"usage":{usage}}}"#);
        assert!(
            decoder.feed(body.as_bytes(), false).is_err(),
            "accepted {usage}"
        );
    }
}

fn ranking_command(count: i64, top_n: i64) -> Command {
    let mut command = Command::default();
    command.expectations.insert("count".into(), count);
    command.expectations.insert("top_n".into(), top_n);
    command
}

#[test]
fn sglang_list_preserves_non_text_and_unknown_usage() {
    let mut decoder = decoder::create(&ranking_command(5, 5));
    let frame = decoder
        .feed(
            br#"[{"index":4,"score":0.9,"meta_info":null},{"index":1,"score":0.8,"document":"b"},{"index":3,"score":0.8,"meta_info":{"id":7}},{"index":0,"score":0.3},{"index":2,"score":-0.2}]"#,
            false,
        )
        .unwrap();
    assert_eq!(
        frame,
        DecodedFrame {
            output_components: 0,
            delta_chars: 0,
            completed: true
        }
    );
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.kind, "non_text");
    assert_eq!(content.chars, 0);
    assert!(content.usage.is_empty());
}

#[test]
fn sglang_top_n_indices_refer_to_original_document_count() {
    let mut decoder = decoder::create(&ranking_command(5, 2));
    decoder
        .feed(
            br#"[{"index":4,"score":0.9},{"index":2,"score":0.1}]"#,
            false,
        )
        .unwrap();
    assert!(decoder.finish("succeeded").1.is_none());
}

#[test]
fn sglang_list_rejects_invalid_ranking_values() {
    for body in [
        r#"[{"index":0,"score":0.9},{"index":0,"score":0.1}]"#,
        r#"[{"index":0,"score":0.1},{"index":1,"score":0.9}]"#,
        r#"[{"index":2,"score":0.9},{"index":1,"score":0.1}]"#,
        r#"[{"index":-1,"score":0.9},{"index":1,"score":0.1}]"#,
        r#"[{"index":0.5,"score":0.9},{"index":1,"score":0.1}]"#,
        r#"[{"index":true,"score":0.9},{"index":1,"score":0.1}]"#,
        r#"[{"index":null,"score":0.9},{"index":1,"score":0.1}]"#,
        r#"[{"score":0.9},{"index":1,"score":0.1}]"#,
        r#"[{"index":0,"score":null},{"index":1,"score":0.1}]"#,
        r#"[{"index":0},{"index":1,"score":0.1}]"#,
        r#"[{"index":0,"score":true},{"index":1,"score":0.1}]"#,
        r#"[{"index":0,"score":"0.9"},{"index":1,"score":0.1}]"#,
        r#"[{"index":0,"score":1e309},{"index":1,"score":0.1}]"#,
        r#"[{"index":0,"score":{}},{"index":1,"score":0.1}]"#,
        r#"[null,{"index":1,"score":0.1}]"#,
        r#"[[0,0.9],{"index":1,"score":0.1}]"#,
    ] {
        let mut decoder = decoder::create(&ranking_command(2, 2));
        assert!(
            decoder.feed(body.as_bytes(), false).is_err(),
            "accepted {body}"
        );
    }
}

#[test]
fn ranking_shapes_do_not_fallback_between_score_keys() {
    for body in [
        r#"[{"index":0,"relevance_score":0.9}]"#,
        r#"{"results":[{"index":0,"score":0.9}]}"#,
        r#"[{"index":0,"score":0.9,"relevance_score":0.9}]"#,
        r#"[{"index":0,"score":0.9,"relevance_score":null}]"#,
        r#"{"results":[{"index":0,"relevance_score":0.9,"score":0.9}]}"#,
        r#"{"results":[{"index":0,"relevance_score":0.9,"score":null}]}"#,
        r#"{"score":0.9,"index":0}"#,
        r#"{"results":[[0,0.9]]}"#,
    ] {
        let mut decoder = decoder::create(&ranking_command(1, 1));
        assert!(
            decoder.feed(body.as_bytes(), false).is_err(),
            "accepted {body}"
        );
    }
    let mut decoder = decoder::create(&ranking_command(2, 2));
    assert!(decoder
        .feed(
            br#"[{"index":0,"score":0.9},{"index":1,"relevance_score":0.1}]"#,
            false
        )
        .is_err());
}

#[test]
fn both_ranking_shapes_require_expected_count_and_nonstreaming() {
    for body in [
        r#"[{"index":0,"score":0.9}]"#,
        r#"{"results":[{"index":0,"relevance_score":0.9}]}"#,
    ] {
        for (count, top_n) in [(0, 1), (-1, 1), (1, 0), (1, -1), (2, 2), (1, 2)] {
            let mut decoder = decoder::create(&ranking_command(count, top_n));
            assert!(decoder.feed(body.as_bytes(), false).is_err());
        }
        let mut decoder = decoder::create(&ranking_command(1, 1));
        assert!(decoder.feed(body.as_bytes(), true).is_err());
    }
    for body in [
        r#"[]"#,
        r#"[{"index":0,"score":0.9},{"index":1,"score":0.1}]"#,
    ] {
        let mut decoder = decoder::create(&ranking_command(2, 1));
        assert!(decoder.feed(body.as_bytes(), false).is_err());
    }
}

#[test]
fn object_ranking_still_accepts_metadata_and_explicit_usage() {
    let mut decoder = decoder::create(&ranking_command(2, 1));
    decoder
        .feed(
            br#"{"id":"response","results":[{"index":1,"relevance_score":0.9,"document":{"text":"b"},"metadata":{"custom":true}}],"usage":{"prompt_tokens":3,"total_tokens":3}}"#,
            false,
        )
        .unwrap();
    let (content, error) = decoder.finish("succeeded");
    assert!(error.is_none());
    assert_eq!(content.kind, "non_text");
    assert_eq!(content.usage["prompt_tokens"], 3);
    assert_eq!(content.usage["total_tokens"], 3);
    assert!(!content.usage.contains_key("completion_tokens"));
}

#[test]
fn ranking_schema_fields_cannot_be_repeated() {
    for body in [
        r#"[{"index":0,"index":0,"score":0.9}]"#,
        r#"[{"index":0,"score":0.8,"score":0.9}]"#,
        r#"{"results":[{"index":0,"index":0,"relevance_score":0.9}]}"#,
        r#"{"results":[{"index":0,"relevance_score":0.8,"relevance_score":0.9}]}"#,
        r#"{"results":[],"results":[{"index":0,"relevance_score":0.9}]}"#,
        r#"{"results":[{"index":0,"relevance_score":0.9}],"usage":{"prompt_tokens":-1,"prompt_tokens":3}}"#,
    ] {
        let mut decoder = decoder::create(&ranking_command(1, 1));
        assert!(
            decoder.feed(body.as_bytes(), false).is_err(),
            "accepted {body}"
        );
    }
}
