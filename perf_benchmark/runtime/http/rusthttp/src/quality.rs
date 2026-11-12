//! Independent bounded answer capture. No request/connection ownership crosses this boundary.
use pyo3::{
    exceptions::{PyRuntimeError, PyValueError},
    prelude::*,
    types::PyBytes,
};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};
use std::thread::ThreadId;

struct Budget {
    limit: usize,
    response: usize,
    used: AtomicUsize,
    owner: ThreadId,
}
#[pyclass(frozen, from_py_object, module = "perf_benchmark._native")]
#[derive(Clone)]
pub struct QualityBudget(Arc<Budget>);
#[pymethods]
impl QualityBudget {
    #[new]
    pub fn new(memory_bytes: usize, max_response_bytes: usize) -> PyResult<Self> {
        if memory_bytes == 0 || max_response_bytes == 0 {
            return Err(PyValueError::new_err("quality budgets must be positive"));
        }
        Ok(Self(Arc::new(Budget {
            limit: memory_bytes,
            response: max_response_bytes,
            used: AtomicUsize::new(0),
            owner: std::thread::current().id(),
        })))
    }
}
struct Reservation(Arc<Budget>);
impl Drop for Reservation {
    fn drop(&mut self) {
        self.0.used.fetch_sub(self.0.response, Ordering::AcqRel);
    }
}
#[pyclass(module = "perf_benchmark._native")]
pub struct QualityBody {
    data: Vec<u8>,
    offset: usize,
    reservation: Option<Reservation>,
}
#[pymethods]
impl QualityBody {
    #[getter]
    fn byte_count(&self) -> usize {
        self.data.len()
    }
    fn read_chunk<'py>(
        &mut self,
        py: Python<'py>,
        max_bytes: usize,
    ) -> PyResult<Bound<'py, PyBytes>> {
        if max_bytes == 0 || max_bytes > 65536 {
            return Err(PyValueError::new_err("chunk size must be in 1..65536"));
        }
        if self
            .reservation
            .as_ref()
            .is_some_and(|r| r.0.owner == std::thread::current().id())
        {
            return Err(PyRuntimeError::new_err(
                "quality body must be read by the sender thread",
            ));
        }
        let end = self.data.len().min(self.offset.saturating_add(max_bytes));
        let result = PyBytes::new(py, &self.data[self.offset..end]);
        self.offset = end;
        Ok(result)
    }
    fn release(&mut self) {
        self.data = Vec::new();
        self.offset = 0;
        self.reservation.take();
    }
}
pub struct Capture {
    budget: QualityBudget,
    body: Option<QualityBody>,
    pub reason: Option<&'static str>,
    candidate: Option<i64>,
    finalized: bool,
    part_index: Option<i64>,
    part_start: usize,
    part_done: bool,
}
pub struct Captured {
    pub body: Option<QualityBody>,
    pub complete: bool,
    pub reason: Option<&'static str>,
}
impl Capture {
    pub fn new(budget: QualityBudget) -> Self {
        Self {
            budget,
            body: None,
            reason: None,
            candidate: None,
            finalized: false,
            part_index: None,
            part_start: 0,
            part_done: false,
        }
    }
    pub fn reject(&mut self, reason: &'static str) {
        self.body.take();
        self.reason = Some(reason);
    }
    pub fn candidate(&mut self, index: i64) {
        if self.candidate.is_some_and(|seen| seen != index) {
            self.reject("multiple_candidates");
        }
        self.candidate = Some(index);
    }
    fn reserve(&mut self) -> bool {
        if self.reason.is_some() {
            return false;
        }
        if self.body.is_some() {
            return true;
        }
        let budget = &self.budget.0;
        if budget
            .used
            .fetch_update(Ordering::AcqRel, Ordering::Acquire, |used| {
                used.checked_add(budget.response)
                    .filter(|n| *n <= budget.limit)
            })
            .is_err()
        {
            self.reject("memory_budget_exhausted");
            return false;
        }
        let reservation = Reservation(budget.clone());
        let mut data = Vec::new();
        if data.try_reserve_exact(budget.response).is_err() {
            drop(reservation);
            self.reject("memory_budget_exhausted");
            return false;
        }
        self.body = Some(QualityBody {
            data,
            offset: 0,
            reservation: Some(reservation),
        });
        true
    }
    pub fn delta(&mut self, text: &str) {
        if text.is_empty() || self.reason.is_some() {
            return;
        }
        if self.finalized {
            self.reject("ambiguous_answer");
            return;
        }
        let current = self.body.as_ref().map_or(0, |body| body.data.len());
        if text.len() > self.budget.0.response.saturating_sub(current) {
            self.reject("response_too_large");
            return;
        }
        if self.reserve() {
            self.body
                .as_mut()
                .unwrap()
                .data
                .extend_from_slice(text.as_bytes());
        }
    }
    fn select_part(&mut self, index: i64) -> bool {
        if self.reason.is_some() {
            return false;
        }
        if self.finalized || index < 0 || self.part_index.is_some_and(|old| index < old) {
            self.reject("ambiguous_answer");
            return false;
        }
        if self.part_index != Some(index) {
            self.part_index = Some(index);
            self.part_start = self.body.as_ref().map_or(0, |body| body.data.len());
            self.part_done = false;
        }
        true
    }
    pub fn part_delta(&mut self, index: i64, text: &str) {
        if !self.select_part(index) {
            return;
        }
        if self.part_done {
            self.reject("ambiguous_answer");
            return;
        }
        self.delta(text);
    }
    pub fn part_snapshot(&mut self, index: i64, raw: &serde_json::value::RawValue) {
        if !self.select_part(index) {
            return;
        }
        let Some(bytes) = JsonText::new(raw) else {
            self.reject("ambiguous_answer");
            return;
        };
        self.snapshot_bytes(self.part_start, bytes);
        self.part_done = true;
    }
    fn snapshot_bytes(
        &mut self,
        start: usize,
        bytes: impl Iterator<Item = Result<u8, ()>> + Clone,
    ) {
        if self.reason.is_some() {
            return;
        }
        let available = self.budget.0.response.saturating_sub(start);
        for (count, byte) in bytes.clone().take(available.saturating_add(1)).enumerate() {
            if byte.is_err() {
                self.reject("ambiguous_answer");
                return;
            }
            if count >= available {
                self.reject("response_too_large");
                return;
            }
        }
        let current = self
            .body
            .as_ref()
            .map_or(&[][..], |body| &body.data[start..]);
        if !current.is_empty() {
            if !current.iter().copied().map(Ok).eq(bytes) {
                self.reject("ambiguous_answer");
            }
        } else if bytes.clone().next().is_some() && self.reserve() {
            for byte in bytes {
                self.body
                    .as_mut()
                    .unwrap()
                    .data
                    .push(byte.expect("validated snapshot bytes"));
            }
        }
    }
    pub fn snapshot<'a>(&mut self, parts: impl Iterator<Item = &'a str> + Clone) {
        self.snapshot_bytes(0, parts.flat_map(str::bytes).map(Ok));
        self.finalized = true;
    }
    pub fn finish(mut self, succeeded: bool) -> Captured {
        let reason = self.reason.or(if !succeeded {
            Some("response_incomplete")
        } else if self.body.is_none() {
            Some("no_text")
        } else {
            None
        });
        Captured {
            body: self.body.take(),
            complete: succeeded && reason.is_none(),
            reason,
        }
    }
}

pub fn validate_single_candidate(
    py: Python<'_>,
    protocol: &str,
    payload: &Bound<'_, PyAny>,
) -> PyResult<()> {
    #[derive(serde::Deserialize)]
    struct Candidates<'a> {
        #[serde(borrow)]
        n: Option<&'a serde_json::value::RawValue>,
        #[serde(borrow)]
        echo: Option<&'a serde_json::value::RawValue>,
        #[serde(borrow)]
        prompt: Option<&'a serde_json::value::RawValue>,
    }
    crate::inspect_immutable_bytes(py, payload, |data| {
        // Borrow raw JSON only: escaped prompt strings are never decoded or copied.
        let value: Candidates<'_> = serde_json::from_slice(data)
            .map_err(|_| PyValueError::new_err("invalid request object"))?;
        if value.n.is_some_and(|n| n.get() != "1") {
            return Err(PyValueError::new_err(
                "quality capture requires a single candidate",
            ));
        }
        if protocol == "openai-completions" {
            if value.echo.is_some_and(|echo| echo.get() != "false") {
                return Err(PyValueError::new_err("quality capture requires echo=false"));
            }
            if !value
                .prompt
                .is_some_and(|prompt| single_prompt(prompt.get()))
            {
                return Err(PyValueError::new_err(
                    "quality capture requires a single candidate prompt",
                ));
            }
        }
        Ok(())
    })?
}

fn single_prompt(raw: &str) -> bool {
    if raw.starts_with('"') {
        return true;
    }
    use serde::Deserializer;
    struct Prompts;
    impl<'de> serde::de::Visitor<'de> for Prompts {
        type Value = bool;
        fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            formatter.write_str("one prompt or one token sequence")
        }
        fn visit_seq<S: serde::de::SeqAccess<'de>>(self, mut seq: S) -> Result<bool, S::Error> {
            let mut count = 0usize;
            let mut all_tokens = true;
            let mut first_is_prompt = false;
            while let Some(value) = seq.next_element::<&serde_json::value::RawValue>()? {
                count = count.saturating_add(1);
                all_tokens &= value.get().parse::<u64>().is_ok();
                if count == 1 {
                    first_is_prompt = value.get().starts_with('"') || token_sequence(value.get());
                }
            }
            Ok(count > 0 && (all_tokens || (count == 1 && first_is_prompt)))
        }
    }
    serde_json::Deserializer::from_str(raw)
        .deserialize_seq(Prompts)
        .unwrap_or(false)
}
fn token_sequence(raw: &str) -> bool {
    use serde::Deserializer;
    struct Tokens;
    impl<'de> serde::de::Visitor<'de> for Tokens {
        type Value = bool;
        fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            formatter.write_str("token IDs")
        }
        fn visit_seq<S: serde::de::SeqAccess<'de>>(self, mut seq: S) -> Result<bool, S::Error> {
            let mut nonempty = false;
            let mut valid = true;
            while let Some(value) = seq.next_element::<&serde_json::value::RawValue>()? {
                nonempty = true;
                valid &= value.get().parse::<u64>().is_ok();
            }
            Ok(nonempty && valid)
        }
    }
    raw.starts_with('[')
        && serde_json::Deserializer::from_str(raw)
            .deserialize_seq(Tokens)
            .unwrap_or(false)
}

/// Iterate a validated, borrowed JSON string using only four bytes of escape scratch.
/// RawValue has validated JSON syntax; invalid Unicode escapes invalidate only capture.
#[derive(Clone)]
struct JsonText<'a> {
    raw: &'a [u8],
    offset: usize,
    escaped: [u8; 4],
    pending: usize,
    pending_end: usize,
}
impl<'a> JsonText<'a> {
    fn new(raw: &'a serde_json::value::RawValue) -> Option<Self> {
        let raw = raw.get().as_bytes();
        (raw.first() == Some(&b'"')).then(|| Self {
            raw: &raw[1..raw.len() - 1],
            offset: 0,
            escaped: [0; 4],
            pending: 0,
            pending_end: 0,
        })
    }
    fn unicode(&mut self) -> Option<u32> {
        let digits = self.raw.get(self.offset..self.offset + 4)?;
        self.offset += 4;
        digits.iter().try_fold(0, |value, byte| {
            Some(
                value * 16
                    + match byte {
                        b'0'..=b'9' => (byte - b'0') as u32,
                        b'a'..=b'f' => (byte - b'a' + 10) as u32,
                        b'A'..=b'F' => (byte - b'A' + 10) as u32,
                        _ => return None,
                    },
            )
        })
    }
    fn decoded_byte(&mut self) -> Option<u8> {
        if self.pending < self.pending_end {
            let byte = self.escaped[self.pending];
            self.pending += 1;
            return Some(byte);
        }
        let byte = *self.raw.get(self.offset)?;
        self.offset += 1;
        if byte != b'\\' {
            return Some(byte);
        }
        let escaped = *self.raw.get(self.offset)?;
        self.offset += 1;
        Some(match escaped {
            b'"' | b'\\' | b'/' => escaped,
            b'b' => 8,
            b'f' => 12,
            b'n' => b'\n',
            b'r' => b'\r',
            b't' => b'\t',
            b'u' => {
                let mut code = self.unicode()?;
                if (0xd800..=0xdbff).contains(&code) {
                    if self.raw.get(self.offset..self.offset + 2) != Some(&b"\\u"[..]) {
                        return None;
                    }
                    self.offset += 2;
                    let low = self.unicode()?;
                    if !(0xdc00..=0xdfff).contains(&low) {
                        return None;
                    }
                    code = 0x10000 + ((code - 0xd800) << 10) + low - 0xdc00;
                }
                let character = char::from_u32(code)?;
                self.pending_end = character.encode_utf8(&mut self.escaped).len();
                self.pending = 1;
                self.escaped[0]
            }
            _ => return None,
        })
    }
}
impl Iterator for JsonText<'_> {
    type Item = Result<u8, ()>;
    fn next(&mut self) -> Option<Self::Item> {
        if self.offset >= self.raw.len() && self.pending >= self.pending_end {
            return None;
        }
        match self.decoded_byte() {
            Some(byte) => Some(Ok(byte)),
            None => {
                self.offset = self.raw.len();
                self.pending = self.pending_end;
                Some(Err(()))
            }
        }
    }
}
pub fn json_text_equals(raw: &serde_json::value::RawValue, expected: &str) -> bool {
    JsonText::new(raw).is_some_and(|text| text.eq(expected.bytes().map(Ok)))
}
