use crate::{http::Http, now, Decoder};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    io::{self, Read, Write},
    os::fd::{AsRawFd, FromRawFd},
    pin::Pin,
    sync::{Arc, Mutex},
    task::{Context, Poll},
};
use tokio::{
    io::{unix::AsyncFd, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, ReadBuf},
    sync::{oneshot, Mutex as AsyncMutex},
    task::JoinSet,
};
use tokio_util::sync::CancellationToken;

#[derive(Default, Deserialize)]
#[serde(default)]
pub struct Command {
    pub expectations: BTreeMap<String, i64>,
    pub notify_start: bool,
    pub session_id: String,
    pub connection_scope: String,
    pub verify_ssl: bool,
    pub id: u64,
    pub kind: String,
    pub body_length: i64,
    pub url: String,
    pub method: String,
    pub headers: BTreeMap<String, String>,
    pub stream: bool,
    pub retain: bool,
    pub timeout: f64,
    pub plan: Plan,
}
#[derive(Default, Deserialize)]
#[serde(default)]
pub struct Plan {
    pub after_outputs: Option<i64>,
    pub after_first_output_ms: Option<f64>,
    pub action: String,
}
#[derive(Default, Serialize)]
pub struct Outcome {
    pub id: u64,
    pub kind: &'static str,
    pub now_ns: i64,
    pub started_ns: Option<i64>,
    pub completed_ns: Option<i64>,
    pub http_status: Option<u16>,
    pub status: &'static str,
    pub error: Option<String>,
    pub error_origin: Option<&'static str>,
    pub retryable: bool,
    pub samples: Vec<[i64; 3]>,
    pub output_chars: i64,
    pub usage: BTreeMap<String, i64>,
    pub finish_reason: Option<String>,
    pub continuation: Option<serde_json::Value>,
    pub continuation_valid: bool,
    pub output_kind: &'static str,
    pub trigger_ns: Option<i64>,
    pub decision_ns: Option<i64>,
    pub applied_ns: Option<i64>,
}
struct Pipe(AsyncFd<std::fs::File>);
impl Pipe {
    fn new(fd: i32) -> io::Result<Self> {
        // Own a duplicate, leaving inherited descriptor ownership unchanged.
        let copied = unsafe { libc::dup(fd) };
        if copied < 0 {
            return Err(io::Error::last_os_error());
        }
        let file = unsafe { std::fs::File::from_raw_fd(copied) };
        let flags = unsafe { libc::fcntl(file.as_raw_fd(), libc::F_GETFL) };
        if flags < 0
            || unsafe { libc::fcntl(file.as_raw_fd(), libc::F_SETFL, flags | libc::O_NONBLOCK) } < 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(Self(AsyncFd::new(file)?))
    }
}
impl AsyncRead for Pipe {
    fn poll_read(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        loop {
            let mut guard = std::task::ready!(self.0.poll_read_ready(cx))?;
            match guard.try_io(|inner| inner.get_ref().read(buf.initialize_unfilled())) {
                Ok(Ok(n)) => {
                    buf.advance(n);
                    return Poll::Ready(Ok(()));
                }
                Ok(Err(e)) => return Poll::Ready(Err(e)),
                Err(_) => continue,
            }
        }
    }
}
impl AsyncWrite for Pipe {
    fn poll_write(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<io::Result<usize>> {
        loop {
            let mut guard = std::task::ready!(self.0.poll_write_ready(cx))?;
            if let Ok(result) = guard.try_io(|inner| inner.get_ref().write(buf)) {
                return Poll::Ready(result);
            }
        }
    }
    fn poll_flush(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<io::Result<()>> {
        Poll::Ready(Ok(()))
    }
    fn poll_shutdown(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<io::Result<()>> {
        Poll::Ready(Ok(()))
    }
}
async fn frame(reader: &mut Pipe) -> io::Result<Command> {
    let size = reader.read_u32().await?;
    if size > 1024 * 1024 {
        return Err(io::Error::other("control frame exceeds 1 MiB"));
    }
    let mut data = vec![0; size as usize];
    reader.read_exact(&mut data).await?;
    serde_json::from_slice(&data).map_err(io::Error::other)
}
async fn send(
    output: &AsyncMutex<Pipe>,
    value: &Outcome,
    _stop: &CancellationToken,
) -> io::Result<()> {
    let data = serde_json::to_vec(value)?;
    let size = u32::try_from(data.len()).map_err(io::Error::other)?;
    tokio::select! {
        _ = tokio::time::sleep(std::time::Duration::from_secs(10)) => Err(io::Error::other("output stalled")),
        result = async {
            let mut writer = output.lock().await;
            writer.write_u32(size).await?;
            writer.write_all(&data).await
        } => result,
    }
}
#[derive(Default)]
struct Pending {
    active: HashMap<u64, CancellationToken>,
    early: HashSet<u64>,
    last: u64,
}
pub async fn serve(factory: fn(&Command) -> Box<dyn Decoder>) -> io::Result<()> {
    let fd: i32 = std::env::args()
        .nth(1)
        .ok_or_else(|| io::Error::other("control fd missing"))?
        .parse()
        .map_err(io::Error::other)?;
    let mut control = Pipe::new(fd)?;
    let mut input = Pipe::new(0)?;
    let output = Arc::new(AsyncMutex::new(Pipe::new(1)?));
    let stop = CancellationToken::new();
    let pending = Arc::new(Mutex::new(Pending::default()));
    let http = Arc::new(Http::default());
    let mut workers = JoinSet::new();
    let control_stop = stop.clone();
    let control_pending = pending.clone();
    let control_task = tokio::spawn(async move {
        loop {
            let command = tokio::select! {
                _ = control_stop.cancelled() => break,
                value = frame(&mut control) => match value { Ok(v) => v, Err(_) => { control_stop.cancel(); break; } },
            };
            match command.kind.as_str() {
                "cancel" => {
                    let mut state = control_pending.lock().unwrap();
                    if let Some(token) = state.active.get(&command.id) {
                        token.cancel();
                    } else if command.id > state.last {
                        state.early.insert(command.id);
                    }
                }
                _ => {
                    control_stop.cancel();
                    break;
                }
            }
        }
    });
    let result = async {
        'commands: loop {
            let command = {
                // read_exact is not cancellation-safe: retain this future while
                // reaping completed requests, including across partial IPC frames.
                let reading = frame(&mut input);
                tokio::pin!(reading);
                loop {
                    tokio::select! {
                        _ = stop.cancelled() => break 'commands,
                        finished = workers.join_next(), if !workers.is_empty() => {
                            finished.unwrap().map_err(io::Error::other)??;
                        },
                        value = &mut reading => match value {
                            Ok(v) => break v,
                            Err(e) if e.kind() == io::ErrorKind::UnexpectedEof => break 'commands,
                            Err(e) => return Err(e),
                        },
                    }
                }
            };
            if command.kind == "hello" || command.kind == "close_session" {
                if command.kind == "close_session" {
                    http.close_session(&command.session_id).await;
                }
                let value = Outcome {
                    id: command.id,
                    kind: if command.kind == "hello" {
                        "hello"
                    } else {
                        "closed"
                    },
                    now_ns: now(),
                    ..Default::default()
                };
                send(&output, &value, &stop).await?;
                continue;
            }
            if command.kind != "request" || command.body_length < 0 {
                return Err(io::Error::other("invalid request"));
            }
            let cancel = stop.child_token();
            {
                let mut state = pending.lock().unwrap();
                if state.early.remove(&command.id) {
                    cancel.cancel();
                }
                state.last = command.id;
                state.active.insert(command.id, cancel.clone());
            }
            let mut body = vec![0; usize::try_from(command.body_length).map_err(io::Error::other)?];
            // A per-request cancellation still consumes the body to preserve framing.
            tokio::select! {
                _ = stop.cancelled() => break,
                result = input.read_exact(&mut body) => { result?; }
            }
            let http = http.clone();
            let output = output.clone();
            let stop = stop.clone();
            let pending = pending.clone();
            workers.spawn(async move {
                let (tx, rx) = oneshot::channel();
                let notification = async {
                    if let Ok(at) = rx.await {
                        let notification = Outcome {
                            id: command.id,
                            kind: "started",
                            now_ns: at,
                            ..Default::default()
                        };
                        send(&output, &notification, &stop).await?;
                    }
                    Ok::<_, io::Error>(())
                };
                let decoder = factory(&command);
                let started = if command.notify_start {
                    Some(tx)
                } else {
                    drop(tx);
                    None
                };
                let execution = http.execute(&command, body, decoder, cancel, started);
                let (mut value, notified) = tokio::join!(execution, notification);
                notified?;
                value.id = command.id;
                value.kind = "result";
                pending.lock().unwrap().active.remove(&command.id);
                send(&output, &value, &stop).await
            });
        }
        Ok(())
    }
    .await;
    stop.cancel();
    while let Some(joined) = workers.join_next().await {
        if joined.is_err() {
            return Err(io::Error::other("worker task panicked"));
        }
    }
    control_task.await.map_err(io::Error::other)?;
    http.close().await;
    result
}
