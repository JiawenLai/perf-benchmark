use perf_rusthttp::{Command, Content, DecodeError, DecodedFrame, Decoder};
use serde::{de, Deserialize};
use std::{collections::BTreeMap, fmt, marker::PhantomData};
pub fn create(cmd: &Command) -> Box<dyn Decoder> {
    Box::new(Rerank {
        count: *cmd.expectations.get("count").unwrap_or(&0),
        top_n: *cmd.expectations.get("top_n").unwrap_or(&0),
        done: false,
        usage: BTreeMap::new(),
    })
}
struct Rerank {
    count: i64,
    top_n: i64,
    done: bool,
    usage: BTreeMap<String, i64>,
}
#[derive(Deserialize)]
struct Row {
    index: Option<usize>,
    relevance_score: Option<f64>,
    #[serde(
        default,
        rename = "score",
        deserialize_with = "perf_rusthttp::error_present"
    )]
    other_score_present: bool,
}
#[derive(Deserialize)]
struct ListRow {
    index: Option<usize>,
    score: Option<f64>,
    #[serde(
        default,
        rename = "relevance_score",
        deserialize_with = "perf_rusthttp::error_present"
    )]
    other_score_present: bool,
}
struct JsonObject<T>(T);
impl<'de, T: Deserialize<'de>> Deserialize<'de> for JsonObject<T> {
    fn deserialize<D: de::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct ObjectVisitor<T>(PhantomData<T>);
        impl<'de, T: Deserialize<'de>> de::Visitor<'de> for ObjectVisitor<T> {
            type Value = JsonObject<T>;

            fn expecting(&self, formatter: &mut fmt::Formatter) -> fmt::Result {
                formatter.write_str("a JSON object")
            }

            fn visit_map<A: de::MapAccess<'de>>(self, map: A) -> Result<Self::Value, A::Error> {
                T::deserialize(de::value::MapAccessDeserializer::new(map)).map(JsonObject)
            }
        }
        // Unlike derived structs, this does not also accept positional arrays.
        deserializer.deserialize_map(ObjectVisitor(PhantomData))
    }
}
#[derive(Deserialize)]
#[serde(untagged)]
enum Response {
    Object(JsonObject<ObjectResponse>),
    List(Vec<JsonObject<ListRow>>),
}
#[derive(Deserialize)]
struct ObjectResponse {
    results: Vec<JsonObject<Row>>,
    #[serde(default)]
    usage: Option<JsonObject<Usage>>,
    #[serde(default, deserialize_with = "perf_rusthttp::error_present")]
    error: bool,
}
#[derive(Default, Deserialize)]
struct Usage {
    prompt_tokens: Option<i64>,
    total_tokens: Option<i64>,
}
impl Rerank {
    fn validate_rows(
        &self,
        rows: impl ExactSizeIterator<Item = (Option<usize>, Option<f64>, bool)>,
    ) -> Result<(), DecodeError> {
        if self.count <= 0 || self.top_n <= 0 || rows.len() != self.top_n as usize {
            return Err(DecodeError::Protocol);
        }
        let mut seen = vec![false; self.count as usize];
        let mut previous = f64::INFINITY;
        for (index, score, other_score_present) in rows {
            // The other schema's key is ambiguous even when its value is null.
            if other_score_present {
                return Err(DecodeError::Protocol);
            }
            let index = index
                .filter(|n| *n < seen.len())
                .ok_or(DecodeError::Protocol)?;
            let score = score
                .filter(|n| n.is_finite() && *n <= previous)
                .ok_or(DecodeError::Protocol)?;
            if seen[index] {
                return Err(DecodeError::Protocol);
            }
            seen[index] = true;
            previous = score;
        }
        Ok(())
    }
}
impl Decoder for Rerank {
    fn feed(&mut self, data: &[u8], stream: bool) -> Result<DecodedFrame, DecodeError> {
        if stream {
            return Err(DecodeError::Protocol);
        }
        let usage = match serde_json::from_slice(data)? {
            Response::Object(JsonObject(v)) => {
                if v.error {
                    return Err(DecodeError::Protocol);
                }
                self.validate_rows(v.results.into_iter().map(|JsonObject(row)| {
                    (row.index, row.relevance_score, row.other_score_present)
                }))?;
                v.usage.map(|JsonObject(usage)| usage).unwrap_or_default()
            }
            Response::List(rows) => {
                self.validate_rows(
                    rows.into_iter()
                        .map(|JsonObject(row)| (row.index, row.score, row.other_score_present)),
                )?;
                Usage::default()
            }
        };
        for (key, value) in [
            ("prompt_tokens", usage.prompt_tokens),
            ("total_tokens", usage.total_tokens),
        ] {
            if let Some(n) = value {
                if n < 0 {
                    return Err(DecodeError::Protocol);
                }
                self.usage.insert(key.into(), n);
            }
        }
        self.done = true;
        Ok(DecodedFrame {
            output_components: 0,
            delta_chars: 0,
            completed: true,
        })
    }
    fn finish(&mut self, status: &str) -> (Content, Option<DecodeError>) {
        (
            Content {
                kind: "non_text",
                usage: std::mem::take(&mut self.usage),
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
