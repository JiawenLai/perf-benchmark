use crate::{
    now,
    sse::Framer,
    wire::{Command, Outcome},
    DecodeError, Decoder,
};
use futures_util::TryStreamExt;
use reqwest::{Client, Response};
use std::{collections::HashMap, time::Duration};
use tokio::io::AsyncReadExt;
use tokio::{
    sync::{oneshot, Mutex},
    time::{sleep_until, Instant},
};
use tokio_util::sync::CancellationToken;

#[derive(Default)]
pub struct Http {
    clients: Mutex<HashMap<(String, bool), Client>>,
}
impl Http {
    pub async fn close_session(&self, id: &str) {
        self.clients
            .lock()
            .await
            .retain(|(session, _), _| session != id);
    }
    pub async fn close(&self) {
        self.clients.lock().await.clear();
    }
    async fn client(&self, cmd: &Command) -> Result<Client, reqwest::Error> {
        let key = (
            if cmd.connection_scope == "session" {
                cmd.session_id.clone()
            } else {
                String::new()
            },
            cmd.verify_ssl,
        );
        let mut clients = self.clients.lock().await;
        if cmd.connection_scope != "request" {
            if let Some(client) = clients.get(&key) {
                return Ok(client.clone());
            }
        }
        let mut builder = Client::builder()
            .danger_accept_invalid_certs(!cmd.verify_ssl)
            .tls_built_in_root_certs(cmd.verify_ssl)
            .redirect(reqwest::redirect::Policy::limited(10))
            .connect_timeout(Duration::from_secs(30))
            .pool_idle_timeout(Duration::from_secs(90))
            .pool_max_idle_per_host(10000)
            .gzip(true);
        if cmd.connection_scope == "session" {
            builder = builder.pool_max_idle_per_host(1).pool_idle_timeout(None);
        }
        if cmd.connection_scope == "request" {
            builder = builder.http1_only().pool_max_idle_per_host(0);
        }
        let client = builder.build()?;
        if cmd.connection_scope != "request" {
            clients.insert(key, client.clone());
        }
        Ok(client)
    }
    pub async fn execute(
        &self,
        cmd: &Command,
        body: Vec<u8>,
        mut decoder: Box<dyn Decoder>,
        cancel: CancellationToken,
        started: Option<oneshot::Sender<i64>>,
    ) -> Outcome {
        let mut out = Outcome {
            status: "succeeded",
            continuation_valid: true,
            samples: Vec::with_capacity(64),
            ..Default::default()
        };
        if !cmd.timeout.is_finite() || cmd.timeout <= 0.0 {
            fail(&mut out, "transport", "TimeoutError", true);
            out.completed_ns = Some(now());
            return out;
        }
        let deadline = Instant::now() + Duration::from_secs_f64(cmd.timeout);
        let mut response = None;
        let mut decode_error = None;
        let mut scenario_at = None;
        let mut scenario_deadline = None;
        let work = async {
            if !matches!(
                cmd.connection_scope.as_str(),
                "request" | "session" | "trial"
            ) || (cmd.connection_scope == "session" && cmd.session_id.is_empty())
            {
                fail(&mut out, "tool", "InvalidConnectionScope", false);
                return;
            }
            let client = match self.client(cmd).await {
                Ok(v) => v,
                Err(_) => {
                    fail(&mut out, "transport", "InvalidRequest", false);
                    return;
                }
            };
            let method = match reqwest::Method::from_bytes(cmd.method.as_bytes()) {
                Ok(v) => v,
                Err(_) => {
                    fail(&mut out, "transport", "InvalidRequest", false);
                    return;
                }
            };
            let mut request = client
                .request(method, &cmd.url)
                .body(bytes::Bytes::from(body));
            for (key, value) in &cmd.headers {
                request = request.header(key, value);
            }
            let request = match request.build() {
                Ok(v) => v,
                Err(_) => {
                    fail(&mut out, "transport", "InvalidRequest", false);
                    return;
                }
            };
            if cancel.is_cancelled() || Instant::now() >= deadline {
                return;
            }
            let at = now();
            out.started_ns = Some(at);
            if let Some(sender) = started {
                let _ = sender.send(at);
            }
            let received = match client.execute(request).await {
                Ok(v) => v,
                Err(_) => {
                    fail(&mut out, "transport", "TransportError", true);
                    out.completed_ns = Some(now());
                    return;
                }
            };
            let status = received.status().as_u16();
            out.http_status = Some(status);
            response = Some(received);
            if status >= 400 {
                fail(
                    &mut out,
                    "service",
                    &format!("HTTP {status}: upstream request rejected"),
                    matches!(status, 429 | 502 | 503 | 504),
                );
                out.completed_ns = Some(now());
                return;
            }
            let mut framer = Framer::default();
            let mut json = Vec::new();
            let mut last = None;
            'reading: loop {
                let received = tokio::select! {
                    biased;
                    _ = async {
                        if let Some((deadline, _)) = scenario_deadline {
                            sleep_until(deadline).await
                        } else {
                            std::future::pending::<()>().await
                        }
                    } => {
                        scenario_at = scenario_deadline.map(|(_, at)| at);
                        break;
                    },
                    value = response.as_mut().unwrap().chunk() => value,
                };
                // Freeze application-read time before framing, decoding, or dispatch.
                let at = now();
                let data = match received {
                    Ok(Some(v)) if !v.is_empty() => v,
                    Ok(Some(_)) => continue,
                    Ok(None) => break,
                    Err(_) => {
                        fail(&mut out, "transport", "TransportError", true);
                        last = Some(at);
                        break;
                    }
                };
                last = Some(at);
                if !cmd.stream {
                    json.extend_from_slice(&data);
                    continue;
                }
                for &byte in data.as_ref() {
                    let event = match framer.push(byte) {
                        Ok(Some(v)) if !v.is_empty() => v,
                        Ok(_) => continue,
                        Err(e) => {
                            decode_error = Some(e);
                            break 'reading;
                        }
                    };
                    match decoder.feed(event.as_bytes(), true) {
                        Ok((chars, done)) => {
                            if chars > 0 {
                                let count = out.samples.len() as i64 + 1;
                                out.samples.push([count, at, chars]);
                                if cmd.plan.after_outputs.is_some_and(|n| count >= n) {
                                    scenario_at = Some(at);
                                    break 'reading;
                                }
                                if count == 1 {
                                    if let Some(ms) = cmd.plan.after_first_output_ms {
                                        let trigger = at + (ms * 1e6) as i64;
                                        scenario_deadline = Some((
                                            Instant::now()
                                                + Duration::from_nanos(
                                                    (trigger - now()).max(0) as u64
                                                ),
                                            trigger,
                                        ));
                                    }
                                }
                            }
                            if done {
                                break 'reading;
                            }
                        }
                        Err(e) => {
                            decode_error = Some(e);
                            break 'reading;
                        }
                    }
                }
            }
            out.completed_ns = Some(last.unwrap_or_else(now));
            if !cmd.stream && out.error_origin != Some("transport") {
                decode_error = decoder.feed(&json, false).err();
            }
        };
        enum End {
            Done,
            Cancel,
            Timeout,
        }
        let end = tokio::select! {
            biased;
            _ = cancel.cancelled() => End::Cancel,
            _ = sleep_until(deadline) => End::Timeout,
            _ = work => End::Done,
        };
        if matches!(end, End::Cancel) || cancel.is_cancelled() {
            cancelled(&mut out, "client", "cancelled", now(), false);
        } else if let Some(at) = scenario_at {
            let count_reached = cmd
                .plan
                .after_outputs
                .is_some_and(|n| out.samples.len() as i64 >= n);
            cancelled(
                &mut out,
                "scenario",
                if count_reached {
                    "output count reached"
                } else {
                    "output delay reached"
                },
                at,
                cmd.plan.action == "fail",
            );
        } else if matches!(end, End::Timeout)
            || Instant::now() >= deadline
            || (out.started_ns.is_none() && out.error.is_none())
        {
            fail(&mut out, "transport", "TimeoutError", true);
            out.completed_ns = Some(now());
        }
        let (content, finish_error) = decoder.finish(out.status);
        out.output_chars = content.chars;
        out.usage = content.usage;
        out.output_kind = if content.kind.is_empty() {
            "text"
        } else {
            content.kind
        };
        out.continuation = content.continuation;
        out.continuation_valid = content.valid;
        out.finish_reason = if content.finish.is_empty() {
            None
        } else {
            Some(content.finish)
        };
        if out.error_origin != Some("transport") && out.status != "cancelled" {
            if let Some(error) = decode_error.or(finish_error) {
                let incomplete = matches!(error, DecodeError::Incomplete);
                fail(
                    &mut out,
                    "protocol",
                    if incomplete {
                        "IncompleteResponse"
                    } else {
                        "ProtocolError"
                    },
                    incomplete,
                );
            }
        }
        // Facts are frozen before bounded connection-reuse cleanup.
        if out.status == "succeeded" {
            if let Some(response) = response.take() {
                let cleanup_deadline = deadline.min(Instant::now() + Duration::from_millis(100));
                tokio::select! {
                    _ = cancel.cancelled() => {},
                    _ = sleep_until(cleanup_deadline) => {},
                    _ = drain(response) => {},
                }
            }
        }
        out
    }
}
async fn drain(response: Response) {
    let stream = response.bytes_stream().map_err(std::io::Error::other);
    let mut reader = tokio_util::io::StreamReader::new(stream).take(65536);
    let _ = tokio::io::copy(&mut reader, &mut tokio::io::sink()).await;
}
fn fail(out: &mut Outcome, origin: &'static str, error: &str, retryable: bool) {
    out.status = "failed";
    out.error_origin = Some(origin);
    out.error = Some(error.to_owned());
    out.retryable = retryable;
}
fn cancelled(
    out: &mut Outcome,
    origin: &'static str,
    reason: &str,
    trigger: i64,
    fail_action: bool,
) {
    out.status = if fail_action { "failed" } else { "cancelled" };
    out.error_origin = Some(origin);
    out.error = Some(reason.into());
    out.retryable = fail_action;
    out.trigger_ns = Some(trigger);
    out.decision_ns = Some(now());
    out.applied_ns = Some(now());
    out.completed_ns = out.applied_ns;
}
