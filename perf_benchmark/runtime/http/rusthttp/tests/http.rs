use perf_rusthttp::{
    http::Http, now, Command, Content, DecodeError, DecodedFrame, Decoder, OUTPUT_CONTENT,
};
use std::time::Duration;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpListener,
};
use tokio_util::sync::CancellationToken;
struct Slow;
impl Decoder for Slow {
    fn feed(&mut self, data: &[u8], _: bool) -> Result<DecodedFrame, DecodeError> {
        std::thread::sleep(Duration::from_millis(20));
        if data == b"[DONE]" {
            Ok(DecodedFrame {
                output_components: 0,
                delta_chars: 0,
                completed: true,
            })
        } else {
            Ok(DecodedFrame {
                output_components: OUTPUT_CONTENT,
                delta_chars: 1,
                completed: false,
            })
        }
    }
    fn finish(&mut self, _: &str) -> (Content, Option<DecodeError>) {
        (
            Content {
                valid: true,
                ..Default::default()
            },
            None,
        )
    }
}
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn parsing_and_http_cleanup_do_not_shift_measurements() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (mut socket, _) = listener.accept().await.unwrap();
        for _ in 0..2 {
            let mut headers = Vec::new();
            while !headers.ends_with(b"\r\n\r\n") {
                headers.push(socket.read_u8().await.unwrap());
            }
            let data = b"data: x\n\ndata: [DONE]\n\n";
            socket
                .write_all(
                    format!(
                        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n{:x}\r\n",
                        data.len()
                    )
                    .as_bytes(),
                )
                .await
                .unwrap();
            socket.write_all(data).await.unwrap();
            socket.write_all(b"\r\n").await.unwrap();
            tokio::time::sleep(Duration::from_millis(60)).await;
            socket.write_all(b"0\r\n\r\n").await.unwrap();
        }
    });
    let http = Http::default();
    for _ in 0..2 {
        let cmd = Command {
            url: format!("http://{address}"),
            method: "POST".into(),
            connection_scope: "trial".into(),
            timeout: 2.,
            stream: true,
            ..Default::default()
        };
        let (tx, rx) = tokio::sync::oneshot::channel();
        http.execute(
            &cmd,
            vec![],
            Box::new(Slow),
            CancellationToken::new(),
            None,
            tx,
        )
        .await;
        let result = rx.await.unwrap();
        assert_eq!(result.status, "succeeded");
        assert_eq!(result.samples.len(), 1);
        assert_eq!(result.completed_ns, Some(result.samples[0][0]));
        assert!(now() - result.completed_ns.unwrap() >= 35_000_000);
    }
    server.await.unwrap();
    http.close().await;
}
#[tokio::test]
async fn expired_request_has_no_start_notification() {
    let (tx, rx) = tokio::sync::oneshot::channel();
    let cmd = Command {
        url: "http://127.0.0.1:1".into(),
        method: "POST".into(),
        connection_scope: "trial".into(),
        timeout: 1e-12,
        ..Default::default()
    };
    let (result_tx, result_rx) = tokio::sync::oneshot::channel();
    Http::default()
        .execute(
            &cmd,
            vec![],
            Box::new(Slow),
            CancellationToken::new(),
            Some(tx),
            result_tx,
        )
        .await;
    let result = result_rx.await.unwrap();
    assert_eq!(result.error.as_deref(), Some("TimeoutError"));
    assert!(result.started_ns.is_none());
    assert!(rx.await.is_err());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn service_error_body_is_drained_and_connection_reused_without_retiming() {
    for (scope, body_length, delay_ms, expected_connections) in [
        ("trial", 4, 40, 1),
        ("session", 4, 40, 1),
        ("trial", 8, 40, 2),
        ("trial", 4, 140, 2),
        ("request", 4, 140, 2),
    ] {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server = tokio::spawn(async move {
            let (mut socket, _) = listener.accept().await.unwrap();
            let mut connections = 1;
            let mut error_body_ns = 0;
            for status in [503, 200] {
                let mut headers = Vec::new();
                while !headers.ends_with(b"\r\n\r\n") {
                    match socket.read_u8().await {
                        Ok(byte) => headers.push(byte),
                        Err(_) => {
                            (socket, _) = listener.accept().await.unwrap();
                            connections += 1;
                            headers.clear();
                        }
                    }
                }
                let data = if status == 503 {
                    b"busy".as_slice()
                } else {
                    b"data: x\n\ndata: [DONE]\n\n".as_slice()
                };
                let length = if status == 503 {
                    body_length
                } else {
                    data.len()
                };
                socket
                    .write_all(
                        format!("HTTP/1.1 {status} Response\r\nContent-Length: {length}\r\n\r\n")
                            .as_bytes(),
                    )
                    .await
                    .unwrap();
                if status == 503 {
                    tokio::time::sleep(Duration::from_millis(delay_ms)).await;
                    error_body_ns = now();
                }
                let _ = socket.write_all(data).await;
            }
            (connections, error_body_ns)
        });
        let http = Http::default();
        let mut failed_completed_ns = None;
        for status in ["failed", "succeeded"] {
            let cmd = Command {
                url: format!("http://{address}"),
                method: "POST".into(),
                connection_scope: scope.into(),
                session_id: "session".into(),
                timeout: 2.,
                stream: true,
                ..Default::default()
            };
            let (tx, rx) = tokio::sync::oneshot::channel();
            http.execute(
                &cmd,
                vec![],
                Box::new(Slow),
                CancellationToken::new(),
                None,
                tx,
            )
            .await;
            let result = rx.await.unwrap();
            assert_eq!(result.status, status);
            if status == "failed" {
                assert_eq!(result.error_origin, Some("service"));
                assert_eq!(result.http_status, Some(503));
                assert!(result.samples.is_empty());
                failed_completed_ns = result.completed_ns;
            }
        }
        let (connections, body_ns) = server.await.unwrap();
        assert_eq!(
            connections, expected_connections,
            "reuse requires a persistent scope and a fully drained HTTP message"
        );
        assert!(
            failed_completed_ns.unwrap() < body_ns,
            "response cleanup must not retime the failed request"
        );
        http.close().await;
    }
}
