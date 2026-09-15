#[path = "../src/decoder.rs"]
mod decoder;
use perf_rustprocess::Command;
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
