use perf_rustprocess::sse::Framer;
#[test]
fn every_boundary_and_partial_eof() {
    let input =
        "\u{feff}: comment\r\ndata: first\r\ndata: second\r\n\r\ndata: third\r\rdata: ignored\n";
    for split in 0..=input.len() {
        let mut framer = Framer::default();
        let mut events = Vec::new();
        for part in [&input.as_bytes()[..split], &input.as_bytes()[split..]] {
            for &byte in part {
                if let Some(event) = framer.push(byte).unwrap() {
                    events.push(event);
                }
            }
        }
        assert_eq!(events, ["first\nsecond", "third"]);
    }
}
#[test]
fn size_excludes_separators_and_includes_partial_tail() {
    for separator in ["\n", "\r", "\r\n"] {
        for extra in ["", "x"] {
            let input = format!(
                ": {}{separator}data:{extra}{separator}{separator}",
                "x".repeat(1024 * 1024 - 7)
            );
            let mut framer = Framer::default();
            assert_eq!(
                input.bytes().any(|b| framer.push(b).is_err()),
                !extra.is_empty()
            );
        }
    }
    let mut framer = Framer::default();
    assert!(format!("{}x", ":x\n".repeat(512 * 1024))
        .bytes()
        .any(|b| framer.push(b).is_err()));
}
