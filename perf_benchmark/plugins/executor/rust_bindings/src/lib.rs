use perf_fast_driver::{FastTrialConfig, SessionTemplate, TurnTemplate};
use perf_rusthttp::binding::{Attempt, NativeTrial, OutputSamples, PreparedBody};
use perf_trace_inflate::TraceHashInflator;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use std::collections::BTreeMap;
use std::sync::{atomic::AtomicBool, Arc};
#[pyfunction]
#[pyo3(signature = (protocol, payload, *, message_only=false))]
fn first_turn_prefix_offset(
    py: Python<'_>,
    protocol: &str,
    payload: &Bound<'_, PyAny>,
    message_only: bool,
) -> PyResult<Option<usize>> {
    use pyo3::exceptions::PyValueError;
    if message_only && protocol != "openai-chat" {
        return Err(PyValueError::new_err("message_only requires openai-chat"));
    }
    let locate = match protocol {
        "openai-chat" => |data: &[u8], message_only| {
            perf_openai_chat::first_turn_prefix_offset(data, message_only)
        },
        "openai-completions" => {
            |data: &[u8], _| perf_openai_completions::first_turn_prefix_offset(data)
        }
        "openai-responses" => {
            |data: &[u8], _| perf_openai_responses::first_turn_prefix_offset(data)
        }
        _ => {
            return Err(PyValueError::new_err(
                "protocol has no first-turn text prefix",
            ))
        }
    };
    perf_rusthttp::inspect_immutable_bytes(py, payload, |data| locate(data, message_only))?
        .map_err(PyValueError::new_err)
}

#[pyfunction]
#[pyo3(signature = (protocol, *, quality_budget=None))]
fn create_trial(
    protocol: &str,
    quality_budget: Option<perf_rusthttp::quality::QualityBudget>,
) -> PyResult<NativeTrial> {
    let factory = match protocol {
        "openai-chat" => perf_openai_chat::create,
        "openai-completions" => perf_openai_completions::create,
        "openai-responses" => perf_openai_responses::create,
        "openai-embeddings" => perf_openai_embeddings::create,
        "rerank" => perf_rerank::create,
        _ => {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "unknown executor protocol",
            ))
        }
    };
    Ok(NativeTrial::new(factory, quality_budget))
}
#[pyfunction]
fn validate_single_candidate(
    py: Python<'_>,
    protocol: &str,
    payload: &Bound<'_, PyAny>,
) -> PyResult<()> {
    perf_rusthttp::quality::validate_single_candidate(py, protocol, payload)
}
#[pyfunction]
fn now() -> i64 {
    perf_rusthttp::now()
}

type PyTurnTuple<'py> = (
    usize,
    Bound<'py, PyBytes>,
    BTreeMap<String, String>,
    BTreeMap<String, i64>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
);
type PySessionTuple<'py> = (String, Vec<PyTurnTuple<'py>>);

#[pyfunction]
fn run_fast_trial<'py>(
    py: Python<'py>,
    config_json: &str,
    sessions: Vec<PySessionTuple<'py>>,
) -> PyResult<String> {
    use pyo3::exceptions::{PyRuntimeError, PyValueError};

    let cfg: FastTrialConfig = serde_json::from_str(config_json)
        .map_err(|e| PyValueError::new_err(format!("invalid fast trial config: {e}")))?;
    let templates: Vec<SessionTemplate> = sessions
        .into_iter()
        .map(|(template_id, turns)| SessionTemplate {
            template_id,
            turns: turns
                .into_iter()
                .map(
                    |(
                        ordinal,
                        body,
                        extra_headers,
                        expectations,
                        estimated_input_tokens,
                        reference_output_tokens,
                        requested_output_tokens,
                    )| TurnTemplate {
                        ordinal,
                        body: bytes::Bytes::copy_from_slice(body.as_bytes()),
                        extra_headers,
                        expectations,
                        estimated_input_tokens,
                        reference_output_tokens,
                        requested_output_tokens,
                    },
                )
                .collect(),
        })
        .collect();

    let cancel_flag = Arc::new(AtomicBool::new(false));
    let cancel_worker = cancel_flag.clone();
    let (done_tx, done_rx) = std::sync::mpsc::channel();
    let handle = std::thread::Builder::new()
        .name("perf-fast-driver".to_owned())
        .spawn(move || {
            let res = perf_fast_driver::run_trial(cfg, templates, cancel_worker);
            let _ = done_tx.send(res);
        })
        .map_err(|e| PyRuntimeError::new_err(format!("failed to spawn fast driver: {e}")))?;

    let done_rx = std::sync::Mutex::new(done_rx);
    // Release the GIL while waiting, periodically checking Python signals for Ctrl-C.
    let result = loop {
        let got = py.detach(|| {
            done_rx
                .lock()
                .unwrap()
                .recv_timeout(std::time::Duration::from_millis(50))
        });
        match got {
            Ok(res) => break res,
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                if py.check_signals().is_err() {
                    cancel_flag.store(true, std::sync::atomic::Ordering::Relaxed);
                    // Wait for clean drain & CSV flush before propagating interrupt.
                    let _ = py.detach(|| done_rx.lock().unwrap().recv());
                    let _ = handle.join();
                    return Err(pyo3::exceptions::PyKeyboardInterrupt::new_err(
                        "fast trial cancelled by signal",
                    ));
                }
            }
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                let _ = handle.join();
                return Err(PyRuntimeError::new_err(
                    "fast driver thread terminated unexpectedly",
                ));
            }
        }
    };
    let _ = handle.join();
    let summary = result.map_err(PyRuntimeError::new_err)?;
    serde_json::to_string(&summary)
        .map_err(|e| PyRuntimeError::new_err(format!("failed to serialize summary: {e}")))
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(create_trial, m)?)?;
    m.add_function(wrap_pyfunction!(now, m)?)?;
    m.add_function(wrap_pyfunction!(run_fast_trial, m)?)?;
    m.add_function(wrap_pyfunction!(validate_single_candidate, m)?)?;
    m.add_function(wrap_pyfunction!(first_turn_prefix_offset, m)?)?;
    m.add_class::<NativeTrial>()?;
    m.add_class::<perf_rusthttp::quality::QualityBudget>()?;
    m.add_class::<perf_rusthttp::quality::QualityBody>()?;
    m.add_class::<PreparedBody>()?;
    m.add_class::<Attempt>()?;
    m.add_class::<OutputSamples>()?;
    m.add_class::<TraceHashInflator>()?;
    m.add(
        "NativeResult",
        m.py()
            .import("perf_benchmark.runtime.http.native_result")?
            .getattr("NativeResult")?,
    )?;
    Ok(())
}

#[cfg(test)]
#[path = "../tests/unit/prefix.rs"]
mod prefix_tests;
