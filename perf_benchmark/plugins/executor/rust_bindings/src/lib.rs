use perf_rusthttp::binding::{Attempt, NativeTrial, OutputSamples, PreparedBody};
use perf_trace_inflate::TraceHashInflator;
use pyo3::prelude::*;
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
#[pyo3(signature = (protocol, *, quality_budget=None, capture_response_frames=false, capture_response_text=false))]
fn create_trial(
    protocol: &str,
    quality_budget: Option<perf_rusthttp::quality::QualityBudget>,
    capture_response_frames: bool,
    capture_response_text: bool,
) -> PyResult<NativeTrial> {
    if capture_response_text && !capture_response_frames {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "response text capture requires response frames",
        ));
    }
    let factory = match protocol {
        "openai-chat" if capture_response_text => perf_openai_chat::create_with_response_text,
        "openai-chat" if capture_response_frames => perf_openai_chat::create_with_response_frames,
        _ if capture_response_frames => {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "response frame timing requires openai-chat",
            ))
        }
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
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(create_trial, m)?)?;
    m.add_function(wrap_pyfunction!(now, m)?)?;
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
