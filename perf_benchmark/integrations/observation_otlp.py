"""Bounded, credential-free HTTP attempt diagnostics; the OTLP SDK owns retries."""

from requests import Session
from requests.exceptions import (
    ConnectionError, ConnectTimeout, ReadTimeout, RequestException, SSLError, Timeout,
)


class OtlpHttpSession(Session):
    def __init__(self, failures):
        super().__init__()
        self.failures = failures

    def request(self, method, url, **kwargs):
        try:
            response = super().request(method, url, **kwargs)
        except RequestException as exc:
            reason = next((name for kind, name in (
                (ConnectTimeout, "connect_timeout"), (ReadTimeout, "read_timeout"),
                (SSLError, "tls_error"), (ConnectionError, "connection_error"),
                (Timeout, "timeout"),
            ) if isinstance(exc, kind)), "request_error")
            self.failures.labels(reason, "").inc()
            raise
        if not response.ok:
            status = str(response.status_code) if 400 <= response.status_code <= 599 else "other"
            self.failures.labels("http_status", status).inc()
        return response
