"""Strict optional quality configuration, with no worker, native import or I/O."""
from dataclasses import asdict, dataclass, fields
from hashlib import sha256
from pathlib import Path
import json
import math
import re
from urllib.parse import urlsplit


def _object(value, kind):
    if not isinstance(value, dict):
        raise TypeError(f"{kind.__name__} must be an object")
    if set(value) - {field.name for field in fields(kind)}:
        raise ValueError(f"unknown {kind.__name__} setting")
    return dict(value)


def _boolean(value, name):
    if type(value) is not bool:
        raise TypeError(f"{name} must be boolean")


def _positive(value, name, *, integer=False):
    valid = type(value) is int if integer else type(value) in (int, float)
    if not valid or not math.isfinite(value) or not 0 < value <= 2**63 - 1:
        raise ValueError(f"{name} requires an explicit positive finite {'integer' if integer else 'number'}")


@dataclass(frozen=True, slots=True)
class QualityRulesSettings:
    enabled: bool = True
    repeat_min_chars: int = 32
    repeat_count: int = 4
    allowed_scripts: tuple[str, ...] = ()

    @classmethod
    def parse(cls, value):
        data = _object(value, cls)
        scripts = data.get("allowed_scripts", ())
        allowed = {"latin", "han", "kana", "hangul", "cyrillic", "arabic", "greek", "hebrew", "devanagari"}
        if not isinstance(scripts, (list, tuple)) or any(s not in allowed for s in scripts):
            raise ValueError("invalid quality rules allowed_scripts")
        data["allowed_scripts"] = tuple(dict.fromkeys(scripts))
        result = cls(**data)
        _boolean(result.enabled, "rules.enabled")
        for name in ("repeat_min_chars", "repeat_count"):
            _positive(getattr(result, name), name, integer=True)
        if result.repeat_count < 2:
            raise ValueError("repeat_count must be at least two")
        return result


@dataclass(frozen=True, slots=True)
class QualityJudgeSettings:
    enabled: bool = True
    endpoint: str | None = None
    model: str | None = None
    api_key_env: str | None = None
    timeout_seconds: float | None = None
    enable_thinking: bool | None = None

    @classmethod
    def parse(cls, value, *, active):
        result = cls(**_object(value, cls))
        _boolean(result.enabled, "judge.enabled")
        if result.enable_thinking is not None:
            _boolean(result.enable_thinking, "judge.enable_thinking")
        if result.endpoint is not None:
            if not isinstance(result.endpoint, str):
                raise ValueError("judge endpoint must be an HTTP URL")
            parsed = urlsplit(result.endpoint)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.port == 0
                    or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment):
                raise ValueError("judge endpoint must be an HTTP URL without credentials or query")
        if result.model is not None and (not isinstance(result.model, str) or not result.model.strip() or len(result.model) > 256):
            raise ValueError("judge model must be a nonempty identifier")
        if result.api_key_env is not None and (not isinstance(result.api_key_env, str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", result.api_key_env)):
            raise ValueError("judge api_key_env must name an environment variable")
        if result.timeout_seconds is not None:
            _positive(result.timeout_seconds, "judge.timeout_seconds")
        if active and result.enabled:
            if result.endpoint is None or result.model is None or result.timeout_seconds is None:
                raise ValueError("enabled judge requires explicit endpoint, model and timeout_seconds")
        return result


@dataclass(frozen=True, slots=True)
class QualitySettings:
    enabled: bool = False
    rules: QualityRulesSettings = QualityRulesSettings()
    judge: QualityJudgeSettings = QualityJudgeSettings()
    max_response_bytes: int | None = None
    memory_bytes: int | None = None
    spool_bytes: int | None = None
    spool_files: int | None = None
    pending_responses: int | None = None
    worker_memory_bytes: int | None = None
    worker_concurrency: int | None = None
    queue_timeout_seconds: float | None = None
    drain_timeout_seconds: float | None = None
    spool_directory: str | None = None

    @classmethod
    def parse(cls, value, *, base_dir: Path | None = None):
        data = _object(value, cls)
        enabled = data.get("enabled", False)
        _boolean(enabled, "response_quality.enabled")
        integers = ("max_response_bytes", "memory_bytes", "spool_bytes", "spool_files",
                    "pending_responses", "worker_memory_bytes", "worker_concurrency")
        durations = ("queue_timeout_seconds", "drain_timeout_seconds")
        for name in (*integers, *durations):
            if enabled or data.get(name) is not None:
                _positive(data.get(name), name, integer=name in integers)
        data["rules"] = QualityRulesSettings.parse(data.get("rules", {}))
        data["judge"] = QualityJudgeSettings.parse(data.get("judge", {}), active=enabled)
        directory = data.get("spool_directory")
        if directory is not None:
            if not isinstance(directory, str) or not directory.strip():
                raise ValueError("spool_directory must be a nonempty path")
            data["spool_directory"] = str(((base_dir or Path.cwd()) / Path(directory).expanduser()).resolve())
        result = cls(**data)
        if result.drain_timeout_seconds is not None and result.drain_timeout_seconds >= 7 * 86400:
            raise ValueError("quality drain deadline must precede seven-day detail expiry")
        if enabled:
            if not result.rules.enabled and not result.judge.enabled:
                raise ValueError("response quality requires at least one checker")
            if result.memory_bytes < result.max_response_bytes or result.spool_bytes < result.max_response_bytes:
                raise ValueError("quality memory and spool must fit a single response")
            if result.worker_memory_bytes < result.worker_slot_bytes:
                raise ValueError("worker_memory_bytes must cover text, encoding and bounded verdict copies")
        return result

    @property
    def worker_slot_bytes(self):
        # Copy allowance, not whole RSS: 32N covers UTF-8 input, up to 4N
        # decoded text, JSON escaping/joining and encoded HTTP request copies.
        # 256 KiB covers two bounded JSON trees (<=128 structural tokens each),
        # 8 KiB envelope/4 KiB verdict, their Unicode/byte buffers and facts.
        return 32 * self.max_response_bytes + 262144

    def checkers(self):
        if not self.enabled:
            return ()
        output = []
        for name, settings, version in (("rules", self.rules, "rules-v1"), ("judge", self.judge, "judge-v1")):
            if not settings.enabled:
                continue
            config = asdict(settings)
            config.pop("api_key_env", None)
            fingerprint = sha256(json.dumps({"version": version, **config}, sort_keys=True,
                                            separators=(",", ":")).encode()).hexdigest()
            output.append({"checker_id": name, "checker_version": version,
                           "config_fingerprint": fingerprint,
                           "judge_model": self.judge.model if name == "judge" else None})
        return tuple(output)

    def safe_summary(self):
        summary = {"enabled": self.enabled, "checkers": self.checkers()}
        if self.enabled:
            summary["limits"] = {field.name: getattr(self, field.name) for field in fields(self)
                                  if field.name not in {"enabled", "rules", "judge", "spool_directory"}}
        return summary
