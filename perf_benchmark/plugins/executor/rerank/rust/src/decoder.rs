use perf_rustprocess::{Command, Content, DecodeError, Decoder};
use serde::Deserialize;
pub fn create(cmd: &Command) -> Box<dyn Decoder> {
    Box::new(Rerank {
        count: *cmd.expectations.get("count").unwrap_or(&0),
        top_n: *cmd.expectations.get("top_n").unwrap_or(&0),
        done: false,
    })
}
struct Rerank {
    count: i64,
    top_n: i64,
    done: bool,
}
#[derive(Deserialize)]
struct Row {
    index: Option<usize>,
    relevance_score: Option<f64>,
}
#[derive(Deserialize)]
struct Response {
    results: Vec<Row>,
    #[serde(default, deserialize_with = "perf_rustprocess::error_present")]
    error: bool,
}
impl Decoder for Rerank {
    fn feed(&mut self, data: &[u8], stream: bool) -> Result<(i64, bool), DecodeError> {
        if stream {
            return Err(DecodeError::Protocol);
        }
        let v: Response = serde_json::from_slice(data)?;
        if v.error || self.count <= 0 || self.top_n <= 0 || v.results.len() != self.top_n as usize {
            return Err(DecodeError::Protocol);
        }
        let mut seen = vec![false; self.count as usize];
        let mut previous = f64::INFINITY;
        for row in v.results {
            let index = row
                .index
                .filter(|n| *n < seen.len())
                .ok_or(DecodeError::Protocol)?;
            let score = row
                .relevance_score
                .filter(|n| n.is_finite() && *n <= previous)
                .ok_or(DecodeError::Protocol)?;
            if seen[index] {
                return Err(DecodeError::Protocol);
            }
            seen[index] = true;
            previous = score;
        }
        self.done = true;
        Ok((0, true))
    }
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>) {
        (
            Content {
                kind: "non_text",
                valid: true,
                ..Default::default()
            },
            if status == "succeeded" && !self.done {
                Some(DecodeError::Incomplete)
            } else {
                None
            },
        )
    }
}
