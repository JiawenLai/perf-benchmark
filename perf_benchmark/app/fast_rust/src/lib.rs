//! Pure-Rust zero-GIL high-throughput load driver reusing `perf-rusthttp` and protocol decoders.

pub mod rng;
pub mod writer;

use std::collections::BTreeMap;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use bytes::Bytes;
use perf_rusthttp::http::Http;
use perf_rusthttp::types::{Command, Outcome, Plan};
use perf_rusthttp::{now, Decoder};
use serde::{Deserialize, Serialize};
use tokio::sync::{oneshot, Semaphore};
use tokio::task::JoinSet;
use tokio::time::{sleep, sleep_until, Instant};
use tokio_util::sync::CancellationToken;

use crate::rng::Rng;
use crate::writer::{AppendWriter, OccupancyRow, RequestRow, WriterMessage};

#[derive(Debug, Clone, Deserialize)]
pub struct WeightedKey {
    pub key: String,
    #[serde(default = "default_one")]
    pub weight: f64,
}

fn default_one() -> f64 {
    1.0
}

#[derive(Debug, Clone, Deserialize)]
pub struct RetryConfig {
    #[serde(default = "default_max_attempts")]
    pub max_attempts: u32,
    #[serde(default = "default_delay_s")]
    pub delay_s: f64,
    #[serde(default = "default_one")]
    pub probability: f64,
    #[serde(default = "default_retry_statuses")]
    pub on_status: Vec<String>,
}

fn default_max_attempts() -> u32 {
    1
}
fn default_delay_s() -> f64 {
    0.2
}
fn default_retry_statuses() -> Vec<String> {
    vec!["failed".to_owned()]
}

impl Default for RetryConfig {
    fn default() -> Self {
        Self {
            max_attempts: 1,
            delay_s: 0.2,
            probability: 1.0,
            on_status: default_retry_statuses(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct CancelConfig {
    #[serde(default = "default_one")]
    pub probability: f64,
    pub after_outputs_min: Option<i64>,
    pub after_outputs_max: Option<i64>,
    pub after_first_output_ms: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ControlConfig {
    pub after_outputs: Option<i64>,
    pub after_first_output_ms: Option<f64>,
    #[serde(default = "default_cancel_action")]
    pub action: String,
    pub expected_status: Option<String>,
    pub expected_http_status: Option<u16>,
}

fn default_cancel_action() -> String {
    "cancel".to_owned()
}

#[derive(Debug, Clone, Deserialize)]
pub struct FastTrialConfig {
    pub protocol: String,
    pub mode: String,
    #[serde(default)]
    pub seed: u64,
    pub max_concurrency: Option<usize>,
    pub max_active_sessions: Option<usize>,
    pub request_rate: Option<f64>,
    pub session_rate: Option<f64>,
    #[serde(default = "default_arrival_distribution")]
    pub arrival_distribution: String,
    pub gamma_shape: Option<f64>,
    pub max_pending_requests: Option<usize>,
    pub max_pending_sessions: Option<usize>,
    pub stop_session_count: Option<u64>,
    pub stop_duration_s: Option<f64>,
    pub ramp_up_s: Option<f64>,
    pub hold_s: Option<f64>,
    #[serde(default = "default_on_exhausted")]
    pub on_exhausted: String,
    #[serde(default = "default_connection_scope")]
    pub connection_scope: String,
    #[serde(default)]
    pub verify_ssl: bool,
    #[serde(default = "default_timeout_seconds")]
    pub timeout_seconds: f64,
    #[serde(default = "default_true")]
    pub stream: bool,
    pub url: String,
    #[serde(default = "default_method")]
    pub method: String,
    #[serde(default)]
    pub base_headers: BTreeMap<String, String>,
    #[serde(default)]
    pub api_keys: Vec<WeightedKey>,
    #[serde(default)]
    pub retry: RetryConfig,
    pub cancel: Option<CancelConfig>,
    pub control: Option<ControlConfig>,
    #[serde(default)]
    pub continue_on_cancel: bool,
    pub requests_csv_path: String,
    pub occupancy_csv_path: String,
    pub itl_csv_path: Option<String>,
    #[serde(default = "default_occupancy_interval_ms")]
    pub occupancy_interval_ms: u64,
    #[serde(default = "default_writer_capacity")]
    pub writer_capacity: usize,
}

fn default_arrival_distribution() -> String {
    "constant".to_owned()
}
fn default_on_exhausted() -> String {
    "stop".to_owned()
}
fn default_connection_scope() -> String {
    "trial".to_owned()
}
fn default_timeout_seconds() -> f64 {
    300.0
}
fn default_true() -> bool {
    true
}
fn default_method() -> String {
    "POST".to_owned()
}
fn default_occupancy_interval_ms() -> u64 {
    50
}
fn default_writer_capacity() -> usize {
    65536
}

#[derive(Debug, Clone)]
pub struct TurnTemplate {
    pub ordinal: usize,
    pub body: Bytes,
    pub extra_headers: BTreeMap<String, String>,
    pub expectations: BTreeMap<String, i64>,
    pub estimated_input_tokens: Option<i64>,
    pub reference_output_tokens: Option<i64>,
    pub requested_output_tokens: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct SessionTemplate {
    pub template_id: String,
    pub turns: Vec<TurnTemplate>,
}

#[derive(Debug, Clone, Serialize)]
pub struct FastTrialSummary {
    pub status: String,
    pub error: Option<String>,
    pub termination_reason: String,
    pub started_ns: i64,
    pub load_started_ns: i64,
    pub hold_started_ns: Option<i64>,
    pub load_ended_ns: i64,
    pub completed_ns: i64,
    pub offered_sessions: u64,
    pub admitted_sessions: u64,
    pub completed_sessions: u64,
    pub succeeded_turns: u64,
    pub failed_turns: u64,
    pub cancelled_turns: u64,
    pub total_attempts: u64,
    pub retries: u64,
    pub peak_in_flight: usize,
    pub peak_active_sessions: usize,
    pub demand_exhausted: bool,
    pub requests_csv_path: String,
    pub occupancy_csv_path: String,
    pub itl_csv_path: Option<String>,
}

type DecoderFactory = fn(&Command) -> Box<dyn Decoder>;

fn decoder_factory(protocol: &str) -> Result<DecoderFactory, String> {
    match protocol {
        "openai-chat" => Ok(perf_openai_chat::create),
        "openai-completions" => Ok(perf_openai_completions::create),
        "openai-responses" => Ok(perf_openai_responses::create),
        "openai-embeddings" => Ok(perf_openai_embeddings::create),
        "rerank" => Ok(perf_rerank::create),
        other => Err(format!("unsupported protocol: {other}")),
    }
}

struct SharedState {
    cfg: FastTrialConfig,
    factory: DecoderFactory,
    http: Arc<Http>,
    writer_tx: std::sync::mpsc::SyncSender<WriterMessage>,
    rng: Mutex<Rng>,
    api_weights: Vec<f64>,
    cancel_token: CancellationToken,
    external_cancel: Arc<AtomicBool>,
    in_flight: AtomicUsize,
    peak_in_flight: AtomicUsize,
    active_sessions: AtomicUsize,
    peak_active_sessions: AtomicUsize,
    offered_sessions: AtomicU64,
    admitted_sessions: AtomicU64,
    completed_sessions: AtomicU64,
    succeeded_turns: AtomicU64,
    failed_turns: AtomicU64,
    cancelled_turns: AtomicU64,
    total_attempts: AtomicU64,
    retries: AtomicU64,
    pending_requests: AtomicUsize,
    fatal_error: Mutex<Option<String>>,
}

impl SharedState {
    fn update_peak(peak: &AtomicUsize, current: usize) {
        let mut prev = peak.load(Ordering::Relaxed);
        while current > prev {
            match peak.compare_exchange_weak(prev, current, Ordering::Relaxed, Ordering::Relaxed) {
                Ok(_) => break,
                Err(actual) => prev = actual,
            }
        }
    }

    fn pick_api_key(&self) -> Option<String> {
        if self.cfg.api_keys.is_empty() {
            return None;
        }
        if self.cfg.api_keys.len() == 1 {
            return Some(self.cfg.api_keys[0].key.clone());
        }
        let mut rng = self.rng.lock().unwrap();
        let idx = rng.pick_weighted(&self.api_weights)?;
        Some(self.cfg.api_keys[idx].key.clone())
    }

    fn build_plan(&self) -> Plan {
        if let Some(ctrl) = &self.cfg.control {
            if ctrl.after_outputs.is_some() || ctrl.after_first_output_ms.is_some() {
                return Plan {
                    after_outputs: ctrl.after_outputs,
                    after_first_output_ms: ctrl.after_first_output_ms,
                    action: ctrl.action.clone(),
                };
            }
        }
        if let Some(cancel) = &self.cfg.cancel {
            let mut rng = self.rng.lock().unwrap();
            if rng.next_f64() < cancel.probability {
                let after_outputs = match (cancel.after_outputs_min, cancel.after_outputs_max) {
                    (Some(lo), Some(hi)) => Some(rng.range_inclusive(lo, hi)),
                    (Some(lo), None) => Some(lo),
                    _ => None,
                };
                return Plan {
                    after_outputs,
                    after_first_output_ms: cancel.after_first_output_ms,
                    action: "cancel".to_owned(),
                };
            }
        }
        Plan::default()
    }

    fn should_retry(&self, attempt_no: u32, outcome: &Outcome) -> bool {
        if attempt_no >= self.cfg.retry.max_attempts {
            return false;
        }
        if outcome.status == "cancelled" {
            return false;
        }
        if !self.cfg.retry.on_status.iter().any(|s| s == outcome.status) {
            return false;
        }
        if outcome.status == "failed" && !outcome.retryable {
            return false;
        }
        if self.cfg.retry.probability <= 0.0 {
            return false;
        }
        if self.cfg.retry.probability >= 1.0 {
            return true;
        }
        let mut rng = self.rng.lock().unwrap();
        rng.next_f64() < self.cfg.retry.probability
    }

    fn check_scenario_passed(&self, outcome: &Outcome) -> Option<bool> {
        let ctrl = self.cfg.control.as_ref()?;
        if ctrl.expected_status.is_none() && ctrl.expected_http_status.is_none() {
            return None;
        }
        let mut ok = true;
        if let Some(expected) = &ctrl.expected_status {
            if outcome.status != expected {
                ok = false;
            }
        }
        if let Some(expected_code) = ctrl.expected_http_status {
            if outcome.http_status != Some(expected_code) {
                ok = false;
            }
        }
        Some(ok)
    }
}

#[allow(clippy::too_many_arguments)]
fn outcome_to_row(
    session_id: &str,
    turn_id: &str,
    turn: &TurnTemplate,
    attempt_no: u32,
    is_final_attempt: bool,
    stream: bool,
    scenario_passed: Option<bool>,
    target_ns: Option<i64>,
    offered_ns: i64,
    admitted_ns: i64,
    out: &Outcome,
    record_itl: bool,
) -> RequestRow {
    let observable: Vec<i64> = out
        .samples
        .iter()
        .filter(|s| s[2] != 0)
        .map(|s| s[0])
        .collect();
    let first_ns = observable.first().copied();
    let last_ns = observable.last().copied();
    let output_event_count = observable.len();

    let ttft_s = match (stream, out.started_ns, first_ns) {
        (true, Some(s), Some(f)) if f >= s => Some((f - s) as f64 / 1e9),
        (true, Some(s), Some(f)) => Some(((f - s).max(0)) as f64 / 1e9),
        _ => None,
    };
    let e2e_s = match (out.started_ns, out.completed_ns) {
        (Some(s), Some(c)) => Some(((c - s).max(0)) as f64 / 1e9),
        _ => None,
    };
    let time_to_last_output_ms = match (out.started_ns, last_ns) {
        (Some(s), Some(l)) => Some(((l - s).max(0)) as f64 / 1e6),
        _ => None,
    };

    let prompt_tokens = out
        .usage
        .get("prompt_tokens")
        .or_else(|| out.usage.get("input_tokens"))
        .copied();
    let completion_tokens = out
        .usage
        .get("completion_tokens")
        .or_else(|| out.usage.get("output_tokens"))
        .copied();
    let cached_tokens = out.usage.get("cached_tokens").copied();

    let tpot_ms = match (
        stream,
        out.output_kind == "text",
        first_ns,
        last_ns,
        completion_tokens,
    ) {
        (true, true, Some(f), Some(l), Some(ct)) if ct > 1 => {
            Some(((l - f).max(0) as f64 / 1e6) / ((ct - 1) as f64))
        }
        _ => None,
    };

    let mut itl_samples_ms = Vec::new();
    let mut itl_sum = 0.0f64;
    let itl_count = observable.len().saturating_sub(1);
    if itl_count > 0 {
        if record_itl {
            itl_samples_ms.reserve(itl_count);
        }
        for pair in observable.windows(2) {
            let dt = ((pair[1] - pair[0]).max(0)) as f64 / 1e6;
            itl_sum += dt;
            if record_itl {
                itl_samples_ms.push(dt);
            }
        }
    }
    let itl_mean_ms = if itl_count > 0 {
        Some(itl_sum / (itl_count as f64))
    } else {
        None
    };

    RequestRow {
        session_id: session_id.to_owned(),
        turn_id: turn_id.to_owned(),
        ordinal: turn.ordinal,
        attempt_no,
        is_final_attempt,
        status: out.status,
        http_status: out.http_status,
        error: out.error.clone(),
        error_origin: out.error_origin,
        response_mode: if stream { "stream" } else { "non_stream" },
        output_kind: out.output_kind,
        finish_reason: out.finish_reason.clone(),
        incomplete_reason: out.incomplete_reason.clone(),
        scenario_passed,
        target_ns,
        offered_ns,
        admitted_ns,
        started_ns: out.started_ns,
        first_ns,
        last_ns,
        completed_ns: out.completed_ns,
        ttft_s,
        e2e_s,
        tpot_ms,
        time_to_last_output_ms,
        itl_mean_ms,
        itl_count,
        output_event_count,
        output_chars: out.output_chars,
        estimated_input_tokens: turn.estimated_input_tokens,
        reference_output_tokens: turn.reference_output_tokens,
        requested_output_tokens: turn.requested_output_tokens,
        prompt_tokens,
        completion_tokens,
        cached_tokens,
        itl_samples_ms,
    }
}

#[allow(clippy::too_many_arguments)]
async fn execute_session(
    shared: Arc<SharedState>,
    session_seq: u64,
    template: SessionTemplate,
    target_ns: Option<i64>,
    offered_ns: i64,
    req_sem: Option<Arc<Semaphore>>,
    req_gate_tx: Option<Arc<Semaphore>>,
    session_permit: Option<tokio::sync::OwnedSemaphorePermit>,
) {
    let _session_permit = session_permit;
    let active = shared.active_sessions.fetch_add(1, Ordering::Relaxed) + 1;
    SharedState::update_peak(&shared.peak_active_sessions, active);
    shared.admitted_sessions.fetch_add(1, Ordering::Relaxed);

    let session_id = format!("s-{session_seq}");
    let record_itl = shared.cfg.itl_csv_path.is_some();

    for (turn_idx, turn) in template.turns.iter().enumerate() {
        if shared.cancel_token.is_cancelled() {
            break;
        }
        let turn_id = format!("{session_id}:t-{turn_idx}");
        let mut attempt_no: u32 = 0;

        loop {
            attempt_no += 1;
            if attempt_no > 1 {
                shared.retries.fetch_add(1, Ordering::Relaxed);
            }

            // Optional request-rate gate (used by session-open-loop).
            if let Some(gate) = &req_gate_tx {
                if let Some(max_pending) = shared.cfg.max_pending_requests {
                    let p = shared.pending_requests.fetch_add(1, Ordering::Relaxed) + 1;
                    if p > max_pending {
                        shared.pending_requests.fetch_sub(1, Ordering::Relaxed);
                        let mut err = shared.fatal_error.lock().unwrap();
                        if err.is_none() {
                            *err = Some(format!(
                                "open-loop pending request queue overflow ({p} > {max_pending})"
                            ));
                        }
                        shared.cancel_token.cancel();
                        break;
                    }
                }
                let acquired = tokio::select! {
                    biased;
                    _ = shared.cancel_token.cancelled() => None,
                    p = gate.acquire() => p.ok(),
                };
                if shared.cfg.max_pending_requests.is_some() {
                    shared.pending_requests.fetch_sub(1, Ordering::Relaxed);
                }
                match acquired {
                    Some(permit) => permit.forget(),
                    None => break,
                }
            }

            // Acquire concurrency slot if bounded.
            let conc_permit = if let Some(sem) = &req_sem {
                let p = tokio::select! {
                    biased;
                    _ = shared.cancel_token.cancelled() => None,
                    res = sem.clone().acquire_owned() => res.ok(),
                };
                match p {
                    Some(permit) => Some(permit),
                    None => break,
                }
            } else {
                None
            };

            let admitted_ns = now();
            shared.total_attempts.fetch_add(1, Ordering::Relaxed);
            let cur_in_flight = shared.in_flight.fetch_add(1, Ordering::Relaxed) + 1;
            SharedState::update_peak(&shared.peak_in_flight, cur_in_flight);

            let mut headers = shared.cfg.base_headers.clone();
            for (k, v) in &turn.extra_headers {
                headers.insert(k.clone(), v.clone());
            }
            if let Some(key) = shared.pick_api_key() {
                headers.insert("Authorization".to_owned(), format!("Bearer {key}"));
            }

            let cmd = Command {
                expectations: turn.expectations.clone(),
                notify_start: false,
                session_id: session_id.clone(),
                connection_scope: shared.cfg.connection_scope.clone(),
                verify_ssl: shared.cfg.verify_ssl,
                body_length: turn.body.len() as i64,
                url: shared.cfg.url.clone(),
                method: shared.cfg.method.clone(),
                headers,
                stream: shared.cfg.stream,
                retain: false,
                timeout: shared.cfg.timeout_seconds,
                plan: shared.build_plan(),
            };

            let decoder = (shared.factory)(&cmd);
            let (tx, rx) = oneshot::channel();
            let attempt_cancel = shared.cancel_token.child_token();
            shared
                .http
                .execute(
                    &cmd,
                    vec![turn.body.clone()],
                    decoder,
                    attempt_cancel,
                    None,
                    tx,
                )
                .await;
            let outcome = rx.await.unwrap_or_else(|_| Outcome {
                status: "failed",
                error: Some("transport channel closed".to_owned()),
                error_origin: Some("transport"),
                completed_ns: Some(now()),
                ..Default::default()
            });

            shared.in_flight.fetch_sub(1, Ordering::Relaxed);
            drop(conc_permit);

            let will_retry =
                !shared.cancel_token.is_cancelled() && shared.should_retry(attempt_no, &outcome);
            let scenario_passed = shared.check_scenario_passed(&outcome);
            let row = outcome_to_row(
                &session_id,
                &turn_id,
                turn,
                attempt_no,
                !will_retry,
                shared.cfg.stream,
                scenario_passed,
                target_ns,
                offered_ns,
                admitted_ns,
                &outcome,
                record_itl,
            );
            let _ = shared.writer_tx.send(WriterMessage::Request(Box::new(row)));

            if will_retry {
                if shared.cfg.retry.delay_s > 0.0 {
                    tokio::select! {
                        _ = shared.cancel_token.cancelled() => break,
                        _ = sleep(Duration::from_secs_f64(shared.cfg.retry.delay_s)) => {}
                    }
                }
                continue;
            }

            match outcome.status {
                "succeeded" => {
                    shared.succeeded_turns.fetch_add(1, Ordering::Relaxed);
                }
                "cancelled" => {
                    shared.cancelled_turns.fetch_add(1, Ordering::Relaxed);
                    if !shared.cfg.continue_on_cancel {
                        break;
                    }
                }
                _ => {
                    shared.failed_turns.fetch_add(1, Ordering::Relaxed);
                }
            }
            break;
        }
    }

    if shared.cfg.connection_scope == "session" {
        shared.http.close_session(&session_id).await;
    }
    shared.active_sessions.fetch_sub(1, Ordering::Relaxed);
    shared.completed_sessions.fetch_add(1, Ordering::Relaxed);
}

struct CorpusCursor {
    templates: Vec<SessionTemplate>,
    index: usize,
    exhausted: bool,
    on_exhausted: String,
}

impl CorpusCursor {
    fn next_session(&mut self) -> Result<Option<SessionTemplate>, String> {
        if self.templates.is_empty() {
            self.exhausted = true;
            if self.on_exhausted == "error" {
                return Err("corpus has zero sessions".to_owned());
            }
            return Ok(None);
        }
        if self.index >= self.templates.len() {
            self.exhausted = true;
            match self.on_exhausted.as_str() {
                "cycle" => self.index = 0,
                "error" => {
                    return Err("corpus exhausted before stop condition was satisfied".to_owned());
                }
                _ => return Ok(None),
            }
        }
        let item = self.templates[self.index].clone();
        self.index += 1;
        Ok(Some(item))
    }
}

pub fn run_trial(
    cfg: FastTrialConfig,
    templates: Vec<SessionTemplate>,
    external_cancel: Arc<AtomicBool>,
) -> Result<FastTrialSummary, String> {
    let factory = decoder_factory(&cfg.protocol)?;
    let writer = AppendWriter::open(
        Path::new(&cfg.requests_csv_path),
        Path::new(&cfg.occupancy_csv_path),
        cfg.itl_csv_path.as_deref().map(Path::new),
        cfg.writer_capacity,
    )
    .map_err(|e| format!("failed to open fast writer: {e}"))?;

    let api_weights: Vec<f64> = cfg.api_keys.iter().map(|k| k.weight).collect();
    let shared = Arc::new(SharedState {
        cfg: cfg.clone(),
        factory,
        http: Arc::new(Http::default()),
        writer_tx: writer.sender(),
        rng: Mutex::new(Rng::new(cfg.seed)),
        api_weights,
        cancel_token: CancellationToken::new(),
        external_cancel,
        in_flight: AtomicUsize::new(0),
        peak_in_flight: AtomicUsize::new(0),
        active_sessions: AtomicUsize::new(0),
        peak_active_sessions: AtomicUsize::new(0),
        offered_sessions: AtomicU64::new(0),
        admitted_sessions: AtomicU64::new(0),
        completed_sessions: AtomicU64::new(0),
        succeeded_turns: AtomicU64::new(0),
        failed_turns: AtomicU64::new(0),
        cancelled_turns: AtomicU64::new(0),
        total_attempts: AtomicU64::new(0),
        retries: AtomicU64::new(0),
        pending_requests: AtomicUsize::new(0),
        fatal_error: Mutex::new(None),
    });

    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .thread_name("perf-fast-tokio")
        .build()
        .map_err(|e| format!("failed to build tokio runtime: {e}"))?;

    let started_ns = now();
    let summary_res =
        runtime.block_on(async { run_trial_async(shared.clone(), templates, started_ns).await });

    // Always close HTTP pools and flush writer cleanly.
    runtime.block_on(async {
        shared.http.close().await;
    });
    drop(shared);
    writer
        .finish()
        .map_err(|e| format!("failed to flush fast writer: {e}"))?;

    summary_res
}

async fn run_trial_async(
    shared: Arc<SharedState>,
    templates: Vec<SessionTemplate>,
    started_ns: i64,
) -> Result<FastTrialSummary, String> {
    // Watch external cancel flag (e.g. Python SIGINT).
    let cancel_watcher = {
        let shared = shared.clone();
        tokio::spawn(async move {
            loop {
                if shared.external_cancel.load(Ordering::Relaxed) {
                    shared.cancel_token.cancel();
                    break;
                }
                if shared.cancel_token.is_cancelled() {
                    break;
                }
                sleep(Duration::from_millis(20)).await;
            }
        })
    };

    // Periodic occupancy sampler (50ms default).
    let occ_stop = CancellationToken::new();
    let occ_handle = {
        let shared = shared.clone();
        let stop = occ_stop.clone();
        let interval = Duration::from_millis(shared.cfg.occupancy_interval_ms.max(10));
        tokio::spawn(async move {
            let mut ticker = tokio::time::interval(interval);
            loop {
                tokio::select! {
                    _ = stop.cancelled() => break,
                    _ = ticker.tick() => {
                        let row = OccupancyRow {
                            timestamp_ns: now(),
                            in_flight: shared.in_flight.load(Ordering::Relaxed),
                            active_sessions: shared.active_sessions.load(Ordering::Relaxed),
                        };
                        let _ = shared.writer_tx.send(WriterMessage::Occupancy(row));
                    }
                }
            }
        })
    };

    let mut cursor = CorpusCursor {
        templates,
        index: 0,
        exhausted: false,
        on_exhausted: shared.cfg.on_exhausted.clone(),
    };

    let load_started_ns = now();
    let start_instant = Instant::now();

    let ramp_s = shared.cfg.ramp_up_s.unwrap_or(0.0).max(0.0);
    let total_duration_s = match (
        shared.cfg.ramp_up_s,
        shared.cfg.hold_s,
        shared.cfg.stop_duration_s,
    ) {
        (_, Some(h), _) => Some(ramp_s + h),
        (None, None, Some(d)) => Some(d),
        _ => None,
    };
    let deadline = total_duration_s.map(|d| start_instant + Duration::from_secs_f64(d));
    let mut hold_started_ns = if shared.cfg.hold_s.is_some() && ramp_s == 0.0 {
        Some(load_started_ns)
    } else {
        None
    };

    let is_open_loop = matches!(
        shared.cfg.mode.as_str(),
        "turn-open-loop" | "session-open-loop"
    );
    let is_session_mode = matches!(
        shared.cfg.mode.as_str(),
        "session-closed-loop" | "session-open-loop"
    );

    let mut handles: JoinSet<()> = JoinSet::new();
    let mut termination_reason = "completed".to_owned();
    let mut seq: u64 = 0;

    if !is_open_loop {
        // Closed-loop mode (turn-closed-loop / session-closed-loop)
        let target_conc = shared.cfg.max_concurrency.unwrap_or(1).max(1);
        let initial_conc = if ramp_s > 0.0 { 1 } else { target_conc };
        let req_sem = Arc::new(Semaphore::new(initial_conc));
        let sess_sem = if is_session_mode {
            let max_s = shared
                .cfg
                .max_active_sessions
                .unwrap_or(target_conc)
                .max(target_conc);
            Some(Arc::new(Semaphore::new(max_s)))
        } else {
            None
        };

        // Ramp-up task releasing permits linearly from 1 -> target_conc over ramp_s.
        let hold_ns_slot = Arc::new(Mutex::new(hold_started_ns));
        let ramp_handle = if ramp_s > 0.0 && target_conc > 1 {
            let sem = req_sem.clone();
            let cancel = shared.cancel_token.clone();
            let hold_slot = hold_ns_slot.clone();
            Some(tokio::spawn(async move {
                let extra = target_conc - 1;
                let step_ns = (ramp_s * 1e9) / (extra as f64);
                for i in 1..=extra {
                    let wake = start_instant + Duration::from_nanos((step_ns * (i as f64)) as u64);
                    tokio::select! {
                        _ = cancel.cancelled() => return,
                        _ = sleep_until(wake) => sem.add_permits(1),
                    }
                }
                *hold_slot.lock().unwrap() = Some(now());
            }))
        } else {
            None
        };

        loop {
            if shared.cancel_token.is_cancelled() {
                termination_reason = "cancelled".to_owned();
                break;
            }
            if let Some(limit) = shared.cfg.stop_session_count {
                if seq >= limit {
                    termination_reason = "session_count".to_owned();
                    break;
                }
            }
            if let Some(dl) = deadline {
                if Instant::now() >= dl {
                    termination_reason = "duration".to_owned();
                    break;
                }
            }

            // Acquire session slot (or concurrency slot for turn-closed-loop) BEFORE admitting next session.
            let (sess_permit, pre_req_permit) = if let Some(s_sem) = &sess_sem {
                let acquired = if let Some(dl) = deadline {
                    tokio::select! {
                        biased;
                        _ = shared.cancel_token.cancelled() => None,
                        _ = sleep_until(dl) => { termination_reason = "duration".to_owned(); None }
                        res = s_sem.clone().acquire_owned() => res.ok(),
                    }
                } else {
                    tokio::select! {
                        biased;
                        _ = shared.cancel_token.cancelled() => None,
                        res = s_sem.clone().acquire_owned() => res.ok(),
                    }
                };
                match acquired {
                    Some(p) => (Some(p), None),
                    None => break,
                }
            } else {
                let acquired = if let Some(dl) = deadline {
                    tokio::select! {
                        biased;
                        _ = shared.cancel_token.cancelled() => None,
                        _ = sleep_until(dl) => { termination_reason = "duration".to_owned(); None }
                        res = req_sem.clone().acquire_owned() => res.ok(),
                    }
                } else {
                    tokio::select! {
                        biased;
                        _ = shared.cancel_token.cancelled() => None,
                        res = req_sem.clone().acquire_owned() => res.ok(),
                    }
                };
                match acquired {
                    Some(p) => (None, Some(p)),
                    None => break,
                }
            };

            let template = match cursor.next_session() {
                Ok(Some(t)) => t,
                Ok(None) => {
                    drop(sess_permit);
                    drop(pre_req_permit);
                    termination_reason = "corpus_exhausted".to_owned();
                    break;
                }
                Err(e) => {
                    drop(sess_permit);
                    drop(pre_req_permit);
                    *shared.fatal_error.lock().unwrap() = Some(e);
                    shared.cancel_token.cancel();
                    termination_reason = "failed".to_owned();
                    break;
                }
            };

            seq += 1;
            let offered_ns = now();
            shared.offered_sessions.fetch_add(1, Ordering::Relaxed);

            let shared_c = shared.clone();
            let req_sem_for_task = if pre_req_permit.is_some() {
                None
            } else {
                Some(req_sem.clone())
            };
            while handles.try_join_next().is_some() {}
            handles.spawn(async move {
                let _hold = pre_req_permit;
                execute_session(
                    shared_c,
                    seq,
                    template,
                    None,
                    offered_ns,
                    req_sem_for_task,
                    None,
                    sess_permit,
                )
                .await;
            });
        }

        if let Some(rh) = ramp_handle {
            rh.abort();
        }
        hold_started_ns = *hold_ns_slot.lock().unwrap();
    } else {
        // Open-loop mode (turn-open-loop / session-open-loop)
        let target_rate = if is_session_mode {
            shared.cfg.session_rate.unwrap_or(1.0)
        } else {
            shared.cfg.request_rate.unwrap_or(1.0)
        };
        let req_sem = shared
            .cfg
            .max_concurrency
            .map(|c| Arc::new(Semaphore::new(c.max(1))));
        let sess_sem = shared
            .cfg
            .max_active_sessions
            .map(|c| Arc::new(Semaphore::new(c.max(1))));

        // Optional independent request-rate pacer for session-open-loop.
        let req_gate = if is_session_mode && shared.cfg.request_rate.is_some() {
            Some(Arc::new(Semaphore::new(0)))
        } else {
            None
        };
        let pacer_stop = CancellationToken::new();
        let pacer_handle =
            if let (Some(gate), Some(r_rate)) = (req_gate.clone(), shared.cfg.request_rate) {
                let stop = pacer_stop.clone();
                let cancel = shared.cancel_token.clone();
                let dist = shared.cfg.arrival_distribution.clone();
                let g_shape = shared.cfg.gamma_shape;
                let pacer_seed = shared.cfg.seed.wrapping_add(0x517C_C1B7);
                Some(tokio::spawn(async move {
                    let mut rng = Rng::new(pacer_seed);
                    let mut next_at = Instant::now();
                    loop {
                        let dt = rng.next_interval_s(&dist, r_rate, g_shape);
                        next_at += Duration::from_secs_f64(dt);
                        tokio::select! {
                            _ = stop.cancelled() => break,
                            _ = cancel.cancelled() => break,
                            _ = sleep_until(next_at) => gate.add_permits(1),
                        }
                    }
                }))
            } else {
                None
            };

        let mut arrival_rng = Rng::new(shared.cfg.seed.wrapping_add(0x9E37_79B9));
        let mut next_instant = start_instant;
        let mut next_target_ns = load_started_ns;

        loop {
            if shared.cancel_token.is_cancelled() {
                termination_reason = "cancelled".to_owned();
                break;
            }
            if let Some(limit) = shared.cfg.stop_session_count {
                if seq >= limit {
                    termination_reason = "session_count".to_owned();
                    break;
                }
            }
            if let Some(dl) = deadline {
                if next_instant >= dl {
                    termination_reason = "duration".to_owned();
                    break;
                }
            }

            if next_instant > Instant::now() {
                let waited = if let Some(dl) = deadline {
                    tokio::select! {
                        biased;
                        _ = shared.cancel_token.cancelled() => false,
                        _ = sleep_until(dl) => { termination_reason = "duration".to_owned(); false }
                        _ = sleep_until(next_instant) => true,
                    }
                } else {
                    tokio::select! {
                        biased;
                        _ = shared.cancel_token.cancelled() => false,
                        _ = sleep_until(next_instant) => true,
                    }
                };
                if !waited {
                    break;
                }
            }

            let elapsed_s = start_instant.elapsed().as_secs_f64();
            if hold_started_ns.is_none() && shared.cfg.hold_s.is_some() && elapsed_s >= ramp_s {
                hold_started_ns = Some(now());
            }

            // Bounded pending check for turn-open-loop when concurrency-limited or slow.
            if !is_session_mode {
                if let Some(max_pending) = shared.cfg.max_pending_requests {
                    let in_flight = shared.in_flight.load(Ordering::Relaxed);
                    let offered = shared.offered_sessions.load(Ordering::Relaxed);
                    let completed = shared.completed_sessions.load(Ordering::Relaxed);
                    let pending = offered
                        .saturating_sub(completed)
                        .saturating_sub(in_flight as u64);
                    if pending as usize >= max_pending {
                        *shared.fatal_error.lock().unwrap() = Some(format!(
                            "open-loop pending request queue overflow ({pending} >= {max_pending})"
                        ));
                        shared.cancel_token.cancel();
                        termination_reason = "failed".to_owned();
                        break;
                    }
                }
            }

            let template = match cursor.next_session() {
                Ok(Some(t)) => t,
                Ok(None) => {
                    termination_reason = "corpus_exhausted".to_owned();
                    break;
                }
                Err(e) => {
                    *shared.fatal_error.lock().unwrap() = Some(e);
                    shared.cancel_token.cancel();
                    termination_reason = "failed".to_owned();
                    break;
                }
            };

            seq += 1;
            let offered_ns = now();
            let this_target_ns = next_target_ns;
            shared.offered_sessions.fetch_add(1, Ordering::Relaxed);

            let shared_c = shared.clone();
            let r_sem = req_sem.clone();
            let s_sem = sess_sem.clone();
            let r_gate = req_gate.clone();
            while handles.try_join_next().is_some() {}
            handles.spawn(async move {
                let s_permit = if let Some(ss) = s_sem {
                    match ss.acquire_owned().await {
                        Ok(p) => Some(p),
                        Err(_) => return,
                    }
                } else {
                    None
                };
                execute_session(
                    shared_c,
                    seq,
                    template,
                    Some(this_target_ns),
                    offered_ns,
                    r_sem,
                    r_gate,
                    s_permit,
                )
                .await;
            });

            // Advance arrival clock using ramp-adjusted rate.
            let eff_rate = if ramp_s > 0.0 && elapsed_s < ramp_s {
                (target_rate * ((elapsed_s + 0.05) / ramp_s).clamp(0.05, 1.0)).max(0.01)
            } else {
                target_rate
            };
            let dt_s = arrival_rng.next_interval_s(
                &shared.cfg.arrival_distribution,
                eff_rate,
                shared.cfg.gamma_shape,
            );
            let dt_ns = (dt_s * 1e9) as u64;
            next_instant += Duration::from_nanos(dt_ns);
            next_target_ns += dt_ns as i64;
        }

        pacer_stop.cancel();
        if let Some(ph) = pacer_handle {
            let _ = ph.await;
        }
    }

    let load_ended_ns = now();

    // Drain in-flight sessions cleanly.
    while handles.join_next().await.is_some() {}

    occ_stop.cancel();
    let _ = occ_handle.await;
    cancel_watcher.abort();

    let completed_ns = now();
    let fatal_error = shared.fatal_error.lock().unwrap().clone();
    let status = if fatal_error.is_some() {
        "failed"
    } else if shared.external_cancel.load(Ordering::Relaxed) {
        "cancelled"
    } else {
        "succeeded"
    };

    Ok(FastTrialSummary {
        status: status.to_owned(),
        error: fatal_error,
        termination_reason,
        started_ns,
        load_started_ns,
        hold_started_ns,
        load_ended_ns,
        completed_ns,
        offered_sessions: shared.offered_sessions.load(Ordering::Relaxed),
        admitted_sessions: shared.admitted_sessions.load(Ordering::Relaxed),
        completed_sessions: shared.completed_sessions.load(Ordering::Relaxed),
        succeeded_turns: shared.succeeded_turns.load(Ordering::Relaxed),
        failed_turns: shared.failed_turns.load(Ordering::Relaxed),
        cancelled_turns: shared.cancelled_turns.load(Ordering::Relaxed),
        total_attempts: shared.total_attempts.load(Ordering::Relaxed),
        retries: shared.retries.load(Ordering::Relaxed),
        peak_in_flight: shared.peak_in_flight.load(Ordering::Relaxed),
        peak_active_sessions: shared.peak_active_sessions.load(Ordering::Relaxed),
        demand_exhausted: cursor.exhausted,
        requests_csv_path: shared.cfg.requests_csv_path.clone(),
        occupancy_csv_path: shared.cfg.occupancy_csv_path.clone(),
        itl_csv_path: shared.cfg.itl_csv_path.clone(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;

    #[test]
    fn closed_loop_sse_mock_roundtrip() {
        let rt = tokio::runtime::Runtime::new().unwrap();
        let addr = rt.block_on(async {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = listener.local_addr().unwrap();
            tokio::spawn(async move {
                loop {
                    let Ok((mut sock, _)) = listener.accept().await else {
                        break;
                    };
                    tokio::spawn(async move {
                        let mut buf = [0u8; 4096];
                        let _ = sock.read(&mut buf).await;
                        let body = concat!(
                            "data: {\"id\":\"1\",\"object\":\"chat.completion.chunk\",\"created\":1,\"model\":\"m\",\"choices\":[{\"index\":0,\"delta\":{\"content\":\"hel\"},\"finish_reason\":null}]}\n\n",
                            "data: {\"id\":\"1\",\"object\":\"chat.completion.chunk\",\"created\":1,\"model\":\"m\",\"choices\":[{\"index\":0,\"delta\":{\"content\":\"lo\"},\"finish_reason\":\"stop\"}]}\n\n",
                            "data: {\"id\":\"1\",\"object\":\"chat.completion.chunk\",\"created\":1,\"model\":\"m\",\"choices\":[],\"usage\":{\"prompt_tokens\":5,\"completion_tokens\":2,\"total_tokens\":7}}\n\n",
                            "data: [DONE]\n\n"
                        );
                        let resp = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = sock.write_all(resp.as_bytes()).await;
                    });
                }
            });
            addr
        });

        let dir = std::env::temp_dir().join(format!("perf-fast-driver-test-{}", now()));
        std::fs::create_dir_all(&dir).unwrap();
        let req_csv = dir.join("requests.csv");
        let occ_csv = dir.join("occupancy.csv");
        let itl_csv = dir.join("itl.csv");

        let cfg = FastTrialConfig {
            protocol: "openai-chat".to_owned(),
            mode: "turn-closed-loop".to_owned(),
            seed: 42,
            max_concurrency: Some(4),
            max_active_sessions: None,
            request_rate: None,
            session_rate: None,
            arrival_distribution: "constant".to_owned(),
            gamma_shape: None,
            max_pending_requests: None,
            max_pending_sessions: None,
            stop_session_count: Some(8),
            stop_duration_s: None,
            ramp_up_s: None,
            hold_s: None,
            on_exhausted: "cycle".to_owned(),
            connection_scope: "request".to_owned(),
            verify_ssl: false,
            timeout_seconds: 10.0,
            stream: true,
            url: format!("http://{addr}/v1/chat/completions"),
            method: "POST".to_owned(),
            base_headers: BTreeMap::from([(
                "Content-Type".to_owned(),
                "application/json".to_owned(),
            )]),
            api_keys: vec![],
            retry: RetryConfig::default(),
            cancel: None,
            control: None,
            continue_on_cancel: false,
            requests_csv_path: req_csv.to_string_lossy().into_owned(),
            occupancy_csv_path: occ_csv.to_string_lossy().into_owned(),
            itl_csv_path: Some(itl_csv.to_string_lossy().into_owned()),
            occupancy_interval_ms: 20,
            writer_capacity: 1024,
        };

        let templates = vec![SessionTemplate {
            template_id: "t0".to_owned(),
            turns: vec![TurnTemplate {
                ordinal: 0,
                body: Bytes::from_static(
                    br#"{"model":"m","stream":true,"messages":[{"role":"user","content":"hi"}]}"#,
                ),
                extra_headers: BTreeMap::new(),
                expectations: BTreeMap::new(),
                estimated_input_tokens: Some(5),
                reference_output_tokens: Some(2),
                requested_output_tokens: Some(16),
            }],
        }];

        let summary = run_trial(cfg, templates, Arc::new(AtomicBool::new(false))).unwrap();
        assert_eq!(summary.status, "succeeded");
        assert_eq!(summary.succeeded_turns, 8);
        assert_eq!(summary.failed_turns, 0);

        let req_text = std::fs::read_to_string(&req_csv).unwrap();
        let lines: Vec<&str> = req_text.lines().collect();
        assert_eq!(lines.len(), 9); // header + 8 rows
        assert!(lines[1].contains(",succeeded,200,"));

        let itl_text = std::fs::read_to_string(&itl_csv).unwrap();
        assert_eq!(itl_text.lines().count(), 9); // header + 8 intervals (2 chunks each)

        let _ = std::fs::remove_dir_all(&dir);
        drop(rt);
        let _ = std::io::stdout().flush();
    }
}
