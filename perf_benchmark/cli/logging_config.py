from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path


LOG_FILE_NAME = "perf-benchmark.log"


def default_log_file() -> str | None:
    log_dir = os.environ.get("PERF_LOG_DIR")
    if not log_dir:
        return None
    return str(Path(log_dir).expanduser() / LOG_FILE_NAME)


def configure_logging(
    log_file: str | None,
    *,
    debug: bool,
    max_bytes: int,
    backup_count: int,
    stream: bool = True,
) -> None:
    if max_bytes <= 0:
        raise ValueError("--log-max-bytes must be positive")
    if backup_count < 0:
        raise ValueError("--log-backup-count must not be negative")
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handlers: list[logging.Handler] = []
    if stream or not log_file:
        handlers.append(logging.StreamHandler())
    if log_file:
        path = Path(log_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                path,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
        )
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        handlers=handlers,
        force=True,
    )
