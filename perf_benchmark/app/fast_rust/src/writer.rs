//! High-throughput append-only buffered CSV writer for fast-driver records.

use std::fmt::Write as _;
use std::fs::File;
use std::io::{self, BufWriter, Write};
use std::path::Path;
use std::sync::mpsc::{self, SyncSender};
use std::thread::{self, JoinHandle};

pub const REQUEST_CSV_HEADER: &str = "session_id,turn_id,ordinal,attempt_no,is_final_attempt,status,http_status,error,error_origin,response_mode,output_kind,finish_reason,incomplete_reason,scenario_passed,target_ns,offered_ns,admitted_ns,started_ns,first_ns,last_ns,completed_ns,ttft_s,e2e_s,tpot_ms,time_to_last_output_ms,itl_mean_ms,itl_count,output_event_count,output_chars,estimated_input_tokens,reference_output_tokens,requested_output_tokens,prompt_tokens,completion_tokens,cached_tokens\n";
pub const OCCUPANCY_CSV_HEADER: &str = "timestamp_ns,in_flight,active_sessions\n";
pub const ITL_CSV_HEADER: &str = "turn_id,itl_ms\n";

#[derive(Debug, Clone)]
pub struct RequestRow {
    pub session_id: String,
    pub turn_id: String,
    pub ordinal: usize,
    pub attempt_no: u32,
    pub is_final_attempt: bool,
    pub status: &'static str,
    pub http_status: Option<u16>,
    pub error: Option<String>,
    pub error_origin: Option<&'static str>,
    pub response_mode: &'static str,
    pub output_kind: &'static str,
    pub finish_reason: Option<String>,
    pub incomplete_reason: Option<String>,
    pub scenario_passed: Option<bool>,
    pub target_ns: Option<i64>,
    pub offered_ns: i64,
    pub admitted_ns: i64,
    pub started_ns: Option<i64>,
    pub first_ns: Option<i64>,
    pub last_ns: Option<i64>,
    pub completed_ns: Option<i64>,
    pub ttft_s: Option<f64>,
    pub e2e_s: Option<f64>,
    pub tpot_ms: Option<f64>,
    pub time_to_last_output_ms: Option<f64>,
    pub itl_mean_ms: Option<f64>,
    pub itl_count: usize,
    pub output_event_count: usize,
    pub output_chars: i64,
    pub estimated_input_tokens: Option<i64>,
    pub reference_output_tokens: Option<i64>,
    pub requested_output_tokens: Option<i64>,
    pub prompt_tokens: Option<i64>,
    pub completion_tokens: Option<i64>,
    pub cached_tokens: Option<i64>,
    pub itl_samples_ms: Vec<f64>,
}

#[derive(Debug, Clone, Copy)]
pub struct OccupancyRow {
    pub timestamp_ns: i64,
    pub in_flight: usize,
    pub active_sessions: usize,
}

pub enum WriterMessage {
    Request(Box<RequestRow>),
    Occupancy(OccupancyRow),
    Stop,
}

pub struct AppendWriter {
    tx: SyncSender<WriterMessage>,
    handle: Option<JoinHandle<io::Result<()>>>,
}

fn push_csv_escaped(buf: &mut String, text: &str) {
    if text.contains([',', '"', '\n', '\r']) {
        buf.push('"');
        for ch in text.chars() {
            if ch == '"' {
                buf.push('"');
            }
            buf.push(ch);
        }
        buf.push('"');
    } else {
        buf.push_str(text);
    }
}

fn push_opt_str(buf: &mut String, val: Option<&str>) {
    if let Some(s) = val {
        push_csv_escaped(buf, s);
    }
}

fn push_opt_i64(buf: &mut String, val: Option<i64>) {
    if let Some(v) = val {
        let _ = write!(buf, "{v}");
    }
}

fn push_opt_u16(buf: &mut String, val: Option<u16>) {
    if let Some(v) = val {
        let _ = write!(buf, "{v}");
    }
}

fn push_opt_f64(buf: &mut String, val: Option<f64>) {
    if let Some(v) = val {
        if v.is_finite() {
            let _ = write!(buf, "{v:.9}");
        }
    }
}

fn push_opt_bool(buf: &mut String, val: Option<bool>) {
    if let Some(v) = val {
        buf.push_str(if v { "true" } else { "false" });
    }
}

fn format_request_row(buf: &mut String, r: &RequestRow) {
    buf.clear();
    push_csv_escaped(buf, &r.session_id);
    buf.push(',');
    push_csv_escaped(buf, &r.turn_id);
    let _ = write!(
        buf,
        ",{},{},{},{},",
        r.ordinal,
        r.attempt_no,
        if r.is_final_attempt { "true" } else { "false" },
        r.status
    );
    push_opt_u16(buf, r.http_status);
    buf.push(',');
    push_opt_str(buf, r.error.as_deref());
    buf.push(',');
    push_opt_str(buf, r.error_origin);
    let _ = write!(buf, ",{},{},", r.response_mode, r.output_kind);
    push_opt_str(buf, r.finish_reason.as_deref());
    buf.push(',');
    push_opt_str(buf, r.incomplete_reason.as_deref());
    buf.push(',');
    push_opt_bool(buf, r.scenario_passed);
    buf.push(',');
    push_opt_i64(buf, r.target_ns);
    let _ = write!(buf, ",{},{}", r.offered_ns, r.admitted_ns);
    buf.push(',');
    push_opt_i64(buf, r.started_ns);
    buf.push(',');
    push_opt_i64(buf, r.first_ns);
    buf.push(',');
    push_opt_i64(buf, r.last_ns);
    buf.push(',');
    push_opt_i64(buf, r.completed_ns);
    buf.push(',');
    push_opt_f64(buf, r.ttft_s);
    buf.push(',');
    push_opt_f64(buf, r.e2e_s);
    buf.push(',');
    push_opt_f64(buf, r.tpot_ms);
    buf.push(',');
    push_opt_f64(buf, r.time_to_last_output_ms);
    buf.push(',');
    push_opt_f64(buf, r.itl_mean_ms);
    let _ = write!(
        buf,
        ",{},{},{},",
        r.itl_count, r.output_event_count, r.output_chars
    );
    push_opt_i64(buf, r.estimated_input_tokens);
    buf.push(',');
    push_opt_i64(buf, r.reference_output_tokens);
    buf.push(',');
    push_opt_i64(buf, r.requested_output_tokens);
    buf.push(',');
    push_opt_i64(buf, r.prompt_tokens);
    buf.push(',');
    push_opt_i64(buf, r.completion_tokens);
    buf.push(',');
    push_opt_i64(buf, r.cached_tokens);
    buf.push('\n');
}

impl AppendWriter {
    pub fn open(
        requests_path: &Path,
        occupancy_path: &Path,
        itl_path: Option<&Path>,
        channel_capacity: usize,
    ) -> io::Result<Self> {
        if let Some(parent) = requests_path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        if let Some(parent) = occupancy_path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let mut req_writer = BufWriter::with_capacity(1024 * 1024, File::create(requests_path)?);
        req_writer.write_all(REQUEST_CSV_HEADER.as_bytes())?;
        let mut occ_writer = BufWriter::with_capacity(256 * 1024, File::create(occupancy_path)?);
        occ_writer.write_all(OCCUPANCY_CSV_HEADER.as_bytes())?;
        let mut itl_writer = match itl_path {
            Some(p) => {
                if let Some(parent) = p.parent() {
                    std::fs::create_dir_all(parent)?;
                }
                let mut w = BufWriter::with_capacity(1024 * 1024, File::create(p)?);
                w.write_all(ITL_CSV_HEADER.as_bytes())?;
                Some(w)
            }
            None => None,
        };

        let (tx, rx) = mpsc::sync_channel::<WriterMessage>(channel_capacity.max(1024));
        let handle = thread::Builder::new()
            .name("perf-fast-writer".to_owned())
            .spawn(move || -> io::Result<()> {
                let mut line = String::with_capacity(512);
                while let Ok(msg) = rx.recv() {
                    match msg {
                        WriterMessage::Request(row) => {
                            format_request_row(&mut line, &row);
                            req_writer.write_all(line.as_bytes())?;
                            if row.is_final_attempt && !row.itl_samples_ms.is_empty() {
                                if let Some(iw) = itl_writer.as_mut() {
                                    for &v in &row.itl_samples_ms {
                                        line.clear();
                                        push_csv_escaped(&mut line, &row.turn_id);
                                        let _ = writeln!(line, ",{v:.6}");
                                        iw.write_all(line.as_bytes())?;
                                    }
                                }
                            }
                        }
                        WriterMessage::Occupancy(occ) => {
                            line.clear();
                            let _ = writeln!(
                                line,
                                "{},{},{}",
                                occ.timestamp_ns, occ.in_flight, occ.active_sessions
                            );
                            occ_writer.write_all(line.as_bytes())?;
                        }
                        WriterMessage::Stop => break,
                    }
                }
                req_writer.flush()?;
                occ_writer.flush()?;
                if let Some(iw) = itl_writer.as_mut() {
                    iw.flush()?;
                }
                Ok(())
            })?;

        Ok(Self {
            tx,
            handle: Some(handle),
        })
    }

    pub fn sender(&self) -> SyncSender<WriterMessage> {
        self.tx.clone()
    }

    pub fn finish(mut self) -> io::Result<()> {
        let _ = self.tx.send(WriterMessage::Stop);
        if let Some(handle) = self.handle.take() {
            handle
                .join()
                .map_err(|_| io::Error::other("fast writer thread panicked"))??;
        }
        Ok(())
    }
}
