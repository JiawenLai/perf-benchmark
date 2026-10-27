//! Offline, deterministic hash prompt inflation. Python owns source parsing and
//! atomic Parquet publishing. Sampling uses tokenizers for all text boundaries;
//! worker scheduling never participates in a block's random seed.
//!
//! The decode/re-encode batch sampling approach is derived from the Apache-2.0
//! blitz-serving/trace-replayer, commit 84c9193ac67ebbf0e08db161bc9b048d597c2f80.

use crossbeam_channel::{bounded, Receiver, RecvTimeoutError, SendTimeoutError, Sender};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use rand::{Rng, SeedableRng};
use rand_chacha::ChaCha8Rng;
use ring::digest::{Context, SHA256};
use serde_json::Value;
use std::collections::HashMap;
use std::fs;
use std::mem::size_of;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;
use tokenizers::Tokenizer;

const WAIT: Duration = Duration::from_millis(20);
type BlockKey = (u64, usize);
type BlockJob = (BlockKey, [u8; 32]);
type BlockResult = (BlockKey, String);

fn boundary_token(
    tokenizer: &Tokenizer,
    tokenizer_path: &str,
    config_path: &str,
) -> Result<String, String> {
    let config: Value = serde_json::from_str(
        &fs::read_to_string(config_path).map_err(|e| format!("tokenizer config: {e}"))?,
    )
    .map_err(|e| format!("tokenizer config: {e}"))?;
    let definition: Value = serde_json::from_str(
        &fs::read_to_string(tokenizer_path).map_err(|e| format!("tokenizer definition: {e}"))?,
    )
    .map_err(|e| format!("tokenizer definition: {e}"))?;
    let preferred = config["eos_token"]
        .as_str()
        .or_else(|| config["eos_token"]["content"].as_str());
    let mut candidates: Vec<(u64, &str)> = definition["added_tokens"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|token| token["special"] == true)
        .filter_map(|token| Some((token["id"].as_u64()?, token["content"].as_str()?)))
        .collect();
    candidates.sort_by_key(|(id, text)| (Some(*text) != preferred, *id));
    for (_, text) in candidates {
        let Some(id) = tokenizer.token_to_id(text) else {
            continue;
        };
        let once = tokenizer.encode(text, false).map_err(|e| e.to_string())?;
        let twice = tokenizer
            .encode(text.repeat(2), false)
            .map_err(|e| e.to_string())?;
        if once.get_ids() == [id] && twice.get_ids() == [id, id] {
            return Ok(text.to_string());
        }
    }
    Err("hash prompt generation requires a special token that round-trips as a stable one-token boundary".into())
}

fn block_seed(seed: u64, scope: &str, key: BlockKey) -> [u8; 32] {
    let mut digest = Context::new(&SHA256);
    digest.update(b"perf-trace-hash-v1\0");
    digest.update(&seed.to_le_bytes());
    digest.update(&(scope.len() as u64).to_le_bytes());
    digest.update(scope.as_bytes());
    digest.update(&key.0.to_le_bytes());
    digest.update(&(key.1 as u64).to_le_bytes());
    let mut result = [0; 32];
    result.copy_from_slice(digest.finish().as_ref());
    result
}

struct BatchSampleContext {
    tokens: Vec<u32>,
    begin: usize,
    batch_size: usize,
}

impl BatchSampleContext {
    fn new(block_size: usize) -> Self {
        Self {
            tokens: Vec::new(),
            begin: 0,
            batch_size: 64.max(block_size * 4),
        }
    }

    fn reload(
        &mut self,
        tokenizer: &Tokenizer,
        vocab: &[u32],
        rng: &mut impl Rng,
    ) -> Result<(), String> {
        if vocab.is_empty() {
            return Err("tokenizer vocabulary is empty".into());
        }
        let ids: Vec<u32> = (0..self.batch_size)
            .map(|_| vocab[rng.gen_range(0..vocab.len())])
            .collect();
        let decoded = tokenizer.decode(&ids, false).map_err(|e| e.to_string())?;
        self.tokens = tokenizer
            .encode(decoded, false)
            .map_err(|e| e.to_string())?
            .get_ids()
            .to_vec();
        self.begin = 0;
        Ok(())
    }
}

fn generate_block(
    tokenizer: &Tokenizer,
    vocab: &[u32],
    boundary: &str,
    size: usize,
    seed: [u8; 32],
    stop: &AtomicBool,
) -> Result<String, String> {
    if size <= 2 {
        return Ok(boundary.repeat(size));
    }
    let mut rng = ChaCha8Rng::from_seed(seed);
    let mut ctx = BatchSampleContext::new(size);
    // A finite bound makes an unsupported tokenizer fail instead of hanging.
    for _ in 0..4096 {
        if stop.load(Ordering::Acquire) {
            return Err("trace block producer stopped".into());
        }
        if ctx.begin + size > ctx.tokens.len() {
            ctx.reload(tokenizer, vocab, &mut rng)?;
        }
        let begin = ctx.begin;
        let mut end = begin + size - 2;
        while end <= ctx.tokens.len() {
            let body = tokenizer
                .decode(&ctx.tokens[begin..end], false)
                .map_err(|e| e.to_string())?;
            let text = format!("{boundary}{body}{boundary}");
            let count = tokenizer
                .encode(text.as_str(), false)
                .map_err(|e| e.to_string())?
                .len();
            if count == size {
                return Ok(text);
            }
            if count > size {
                break;
            }
            end += 1;
        }
        ctx.begin = end.min(ctx.tokens.len());
    }
    Err(format!(
        "tokenizer could not produce an exact {size}-token hash block"
    ))
}

fn producer_loop(
    tokenizer: Tokenizer,
    vocab: Arc<Vec<u32>>,
    boundary: Arc<String>,
    jobs: Receiver<BlockJob>,
    results: Sender<BlockResult>,
    stop: Arc<AtomicBool>,
) -> Result<(), String> {
    while !stop.load(Ordering::Acquire) {
        let (key, seed) = match jobs.recv_timeout(WAIT) {
            Ok(job) => job,
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => return Ok(()),
        };
        let text = generate_block(&tokenizer, &vocab, &boundary, key.1, seed, &stop)?;
        let mut pending = (key, text);
        while !stop.load(Ordering::Acquire) {
            match results.send_timeout(pending, WAIT) {
                Ok(()) => break,
                Err(SendTimeoutError::Disconnected(_)) => return Ok(()),
                Err(SendTimeoutError::Timeout(value)) => pending = value,
            }
        }
    }
    Ok(())
}

struct TokenSampler {
    block_size: usize,
    capacity: usize,
    job_tx: Sender<BlockJob>,
    result_rx: Receiver<BlockResult>,
    stop: Arc<AtomicBool>,
    active: Arc<AtomicUsize>,
    error: Arc<Mutex<Option<String>>>,
    threads: Vec<JoinHandle<()>>,
}

impl TokenSampler {
    fn new(
        tokenizer: Tokenizer,
        boundary: String,
        block_size: usize,
        workers: usize,
        capacity: usize,
    ) -> Result<Self, String> {
        if block_size == 0 || workers == 0 || capacity == 0 {
            return Err("block_size, workers and queue_capacity must be positive".into());
        }
        let mut ids: Vec<u32> = tokenizer.get_vocab(true).into_values().collect();
        ids.sort_unstable();
        ids.dedup();
        let vocab = Arc::new(ids);
        let boundary = Arc::new(boundary);
        let (job_tx, job_rx) = bounded(capacity);
        let (result_tx, result_rx) = bounded(capacity);
        let stop = Arc::new(AtomicBool::new(false));
        let active = Arc::new(AtomicUsize::new(workers));
        let error = Arc::new(Mutex::new(None));
        let mut threads = Vec::with_capacity(workers);
        for index in 0..workers {
            let (tokenizer, vocab, boundary, jobs, results) = (
                tokenizer.clone(),
                vocab.clone(),
                boundary.clone(),
                job_rx.clone(),
                result_tx.clone(),
            );
            let (stopped, count, failure) = (stop.clone(), active.clone(), error.clone());
            let handle = thread::Builder::new()
                .name(format!("trace-block-{index}"))
                .spawn(move || {
                    let result = catch_unwind(AssertUnwindSafe(|| {
                        producer_loop(tokenizer, vocab, boundary, jobs, results, stopped.clone())
                    }));
                    let message = match result {
                        Ok(Ok(())) => None,
                        Ok(Err(message)) => Some(message),
                        Err(_) => Some("trace block producer panicked".into()),
                    };
                    if let Some(message) = message {
                        let mut error = failure.lock().unwrap_or_else(|e| e.into_inner());
                        if error.is_none() {
                            *error = Some(message);
                        }
                        stopped.store(true, Ordering::Release);
                    }
                    count.fetch_sub(1, Ordering::AcqRel);
                });
            match handle {
                Ok(handle) => threads.push(handle),
                Err(e) => {
                    stop.store(true, Ordering::Release);
                    for handle in threads {
                        let _ = handle.join();
                    }
                    return Err(format!("could not start trace block producer: {e}"));
                }
            }
        }
        Ok(Self {
            block_size,
            capacity,
            job_tx,
            result_rx,
            stop,
            active,
            error,
            threads,
        })
    }

    fn check(&self) -> Result<(), String> {
        if let Some(message) = self
            .error
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .as_ref()
        {
            return Err(message.clone());
        }
        if self.active.load(Ordering::Acquire) == 0 || self.stop.load(Ordering::Acquire) {
            return Err("trace block producer stopped".into());
        }
        Ok(())
    }

    fn get_many(&self, jobs: &[BlockJob]) -> Result<Vec<BlockResult>, String> {
        if jobs
            .iter()
            .any(|(key, _)| key.1 == 0 || key.1 > self.block_size)
        {
            return Err("invalid text block length".into());
        }
        let mut output = Vec::with_capacity(jobs.len());
        // At most capacity jobs are outstanding, so both channels remain bounded
        // and sending a batch cannot deadlock against a full results channel.
        for batch in jobs.chunks(self.capacity) {
            for job in batch {
                self.check()?;
                loop {
                    match self.job_tx.send_timeout(*job, WAIT) {
                        Ok(()) => break,
                        Err(SendTimeoutError::Disconnected(_)) => {
                            self.check()?;
                            return Err("trace block producer stopped".into());
                        }
                        Err(SendTimeoutError::Timeout(_)) => self.check()?,
                    }
                }
            }
            for _ in batch {
                loop {
                    match self.result_rx.recv_timeout(WAIT) {
                        Ok(block) => {
                            output.push(block);
                            break;
                        }
                        Err(RecvTimeoutError::Disconnected) => {
                            self.check()?;
                            return Err("trace block producer stopped".into());
                        }
                        Err(RecvTimeoutError::Timeout) => self.check()?,
                    }
                }
            }
        }
        Ok(output)
    }
}

impl Drop for TokenSampler {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        for thread in self.threads.drain(..) {
            let _ = thread.join();
        }
    }
}

struct Inflator {
    sampler: TokenSampler,
    seed: u64,
    scope: Option<String>,
    blocks: HashMap<BlockKey, String>,
    last_prompt: Option<(usize, Vec<u64>, String)>,
    text_bytes: usize,
    cache_max_bytes: usize,
    hits: u64,
    misses: u64,
    partial_blocks: u64,
    peak_cache_bytes: usize,
}

impl Inflator {
    fn check_budget(&mut self, additional_bytes: usize) -> Result<(), String> {
        let bytes = self.text_bytes
            + self.blocks.capacity() * (size_of::<(BlockKey, String)>() + 1)
            + self.last_prompt.as_ref().map_or(0, |(_, hashes, text)| {
                hashes.capacity() * size_of::<u64>() + text.capacity()
            })
            + additional_bytes;
        self.peak_cache_bytes = self.peak_cache_bytes.max(bytes);
        if bytes > self.cache_max_bytes {
            return Err(format!(
                "trace hash cache exceeded cache_max_bytes: {bytes} > {}",
                self.cache_max_bytes
            ));
        }
        Ok(())
    }

    fn set_scope(&mut self, scope: String) {
        if self.scope.as_ref() != Some(&scope) {
            self.blocks = HashMap::new();
            self.last_prompt = None;
            self.text_bytes = 0;
            self.scope = Some(scope);
        }
    }

    fn inflate(&mut self, length: usize, hashes: &[u64]) -> Result<String, String> {
        let block_size = self.sampler.block_size;
        if length == 0 || hashes.len() != length.div_ceil(block_size) {
            return Err("hash_ids count does not match input_length".into());
        }
        let scope = self
            .scope
            .as_deref()
            .ok_or("hash scope must be set before inflation")?;
        if let Some((previous_length, previous_hashes, prompt)) = &self.last_prompt {
            if *previous_length == length && previous_hashes == hashes {
                self.hits += hashes.len() as u64;
                return Ok(prompt.clone());
            }
        }
        self.last_prompt = None;
        let keys: Vec<BlockKey> = hashes
            .iter()
            .enumerate()
            .map(|(index, id)| (*id, block_size.min(length - index * block_size)))
            .collect();
        let mut missing = Vec::new();
        let mut seen = std::collections::HashSet::new();
        for key in &keys {
            if self.blocks.contains_key(key) || !seen.insert(*key) {
                self.hits += 1;
            } else {
                missing.push((*key, block_seed(self.seed, scope, *key)));
            }
        }
        for jobs in missing.chunks(self.sampler.capacity) {
            for (key, text) in self.sampler.get_many(jobs)? {
                self.text_bytes += text.capacity();
                self.blocks.insert(key, text);
                self.misses += 1;
                self.partial_blocks += u64::from(key.1 < block_size);
                self.check_budget(0)?;
            }
        }
        let mut prompt = String::with_capacity(length.saturating_mul(8));
        for key in keys {
            prompt.push_str(&self.blocks[&key]);
        }
        let candidate = (length, hashes.to_vec(), prompt.clone());
        self.check_budget(candidate.1.capacity() * size_of::<u64>() + candidate.2.capacity())?;
        self.last_prompt = Some(candidate);
        Ok(prompt)
    }
}

#[pyclass(module = "perf_benchmark._native")]
pub struct TraceHashInflator {
    inner: Mutex<Option<Inflator>>,
}

#[pymethods]
impl TraceHashInflator {
    #[new]
    fn new(
        tokenizer_path: &str,
        tokenizer_config_path: &str,
        block_size: usize,
        workers: usize,
        queue_capacity: usize,
        cache_max_bytes: usize,
        seed: u64,
    ) -> PyResult<Self> {
        if cache_max_bytes == 0 {
            return Err(PyValueError::new_err("cache_max_bytes must be positive"));
        }
        let tokenizer = Tokenizer::from_file(tokenizer_path)
            .map_err(|e| PyValueError::new_err(format!("could not load tokenizer.json: {e}")))?;
        let boundary = boundary_token(&tokenizer, tokenizer_path, tokenizer_config_path)
            .map_err(PyValueError::new_err)?;
        let sampler = TokenSampler::new(tokenizer, boundary, block_size, workers, queue_capacity)
            .map_err(PyValueError::new_err)?;
        Ok(Self {
            inner: Mutex::new(Some(Inflator {
                sampler,
                seed,
                scope: None,
                blocks: HashMap::new(),
                last_prompt: None,
                text_bytes: 0,
                cache_max_bytes,
                hits: 0,
                misses: 0,
                partial_blocks: 0,
                peak_cache_bytes: 0,
            })),
        })
    }

    fn inflate(&self, py: Python<'_>, length: usize, hash_ids: Vec<u64>) -> PyResult<String> {
        py.detach(|| {
            self.inner
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .as_mut()
                .ok_or_else(|| "trace hash inflator is closed".to_string())?
                .inflate(length, &hash_ids)
        })
        .map_err(PyValueError::new_err)
    }

    fn set_scope(&self, py: Python<'_>, scope: String) -> PyResult<()> {
        if scope.is_empty() {
            return Err(PyValueError::new_err("hash scope must not be empty"));
        }
        py.detach(|| {
            self.inner
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .as_mut()
                .ok_or_else(|| "trace hash inflator is closed".to_string())?
                .set_scope(scope);
            Ok::<(), String>(())
        })
        .map_err(PyValueError::new_err)
    }

    fn stats(&self) -> PyResult<(u64, u64, u64, usize)> {
        let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let inner = guard
            .as_ref()
            .ok_or_else(|| PyRuntimeError::new_err("trace hash inflator is closed"))?;
        Ok((
            inner.hits,
            inner.misses,
            inner.partial_blocks,
            inner.peak_cache_bytes,
        ))
    }

    fn close(&self, py: Python<'_>) {
        py.detach(|| {
            self.inner.lock().unwrap_or_else(|e| e.into_inner()).take();
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokenizers::models::bpe::BPE;

    #[test]
    fn producer_failure_is_reported_instead_of_blocking_consumer() {
        let sampler =
            TokenSampler::new(Tokenizer::new(BPE::default()), "boundary".into(), 16, 2, 2).unwrap();
        let error = sampler.get_many(&[((7, 16), [0; 32])]).unwrap_err();
        assert!(error.contains("tokenizer vocabulary is empty"), "{error}");
        let active = sampler.active.clone();
        drop(sampler);
        assert_eq!(active.load(Ordering::Acquire), 0);
    }

    #[test]
    fn invalid_block_shape_is_rejected_before_sampling() {
        let sampler =
            TokenSampler::new(Tokenizer::new(BPE::default()), "boundary".into(), 16, 1, 2).unwrap();
        for size in [0, 17] {
            assert_eq!(
                sampler.get_many(&[((7, size), [0; 32])]).unwrap_err(),
                "invalid text block length"
            );
        }
    }

    #[test]
    fn seed_has_unambiguous_scope_and_hash_boundaries() {
        assert_eq!(
            block_seed(1, "root", (2, 64)),
            block_seed(1, "root", (2, 64))
        );
        assert_ne!(
            block_seed(1, "root", (2, 64)),
            block_seed(2, "root", (2, 64))
        );
        assert_ne!(
            block_seed(1, "root", (2, 64)),
            block_seed(1, "other", (2, 64))
        );
        assert_ne!(
            block_seed(1, "root", (2, 64)),
            block_seed(1, "root", (3, 64))
        );
        assert_ne!(
            block_seed(1, "root", (2, 64)),
            block_seed(1, "root", (2, 32))
        );
    }
}
