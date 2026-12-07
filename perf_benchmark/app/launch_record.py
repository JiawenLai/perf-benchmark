"""Private, runnable configuration snapshots for workbench tasks."""

from datetime import datetime, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import yaml

from perf_benchmark.core.launch_environment import credential
from perf_benchmark.plugins.saver.sqlite.archive import expires_at


LAUNCH_FILE = ".replay.yaml"
REPLAY_FIELD = "workbench_replay"
REPLAY_COOKIE_PREFIX = "perf_replay_owner_"
FORM_CREDENTIAL_NAMES_ENV = "PERF_WORKBENCH_FORM_CREDENTIAL_NAMES"


def owner_digest(token):
    if isinstance(token, str) and re.fullmatch(r"[0-9a-f]{64}", token):
        return hashlib.sha256(token.encode("ascii")).hexdigest()
    return ""


def replay_cookie_name(owner):
    return REPLAY_COOKIE_PREFIX + owner


def launch_available(directory, record, cookies):
    owner = record.get("replay_owner")
    if not isinstance(owner, str) or not owner:
        return False
    token = cookies.get(replay_cookie_name(owner))
    if not hmac.compare_digest(owner, owner_digest(token)):
        return False
    expiry = expires_at(record.get("finished_at"))
    path = directory / LAUNCH_FILE
    return ((expiry is None or datetime.now(timezone.utc) < datetime.fromisoformat(expiry))
            and not path.is_symlink() and path.is_file())


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _credential_names(config):
    pipeline = _mapping(config.get("pipeline"))
    executor = _mapping(_mapping(pipeline.get("executor")).get("settings"))
    keys = executor.get("api_keys")
    names = {entry.get("env") for entry in keys if isinstance(entry, dict)
             and isinstance(entry.get("env"), str)} if isinstance(keys, list) else set()
    saver = _mapping(_mapping(pipeline.get("saver")).get("settings"))
    gateway = _mapping(saver.get("body_store")).get("gateway_token_env")
    judge = _mapping(_mapping(config.get("response_quality")).get("judge")).get("api_key_env")
    names.update(name for name in (gateway, judge) if isinstance(name, str))
    exporters = _mapping(pipeline.get("exporter")).get("plugins")
    for entry in exporters if isinstance(exporters, list) else ():
        if not isinstance(entry, dict) or entry.get("plugin") != "response-inspector":
            continue
        key = _mapping(entry.get("settings")).get("apikey")
        match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", key) if isinstance(key, str) else None
        if match:
            names.add(match[1])
    return names


def replay_options(config):
    if REPLAY_FIELD not in config:
        return None
    value = config.pop(REPLAY_FIELD)
    expected = {"base_dir", "credentials"}
    if "generate_dataset" in config:
        expected.add("tokenizer_root")
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError("无效的工作台启动快照。")
    base = value["base_dir"]
    credentials = value["credentials"]
    if not isinstance(base, str) or not Path(base).is_absolute():
        raise ValueError("启动快照缺少原始配置目录。")
    if (not isinstance(credentials, dict) or credentials.keys() - _credential_names(config)
            or any(not isinstance(secret, str) for secret in credentials.values())):
        raise ValueError("启动快照的凭据配置无效。")
    tokenizer_root = None
    if "tokenizer_root" in value:
        root = value["tokenizer_root"]
        if not isinstance(root, str) or not Path(root).is_absolute():
            raise ValueError("启动快照缺少生成语料的 tokenizer 目录。")
        tokenizer_root = Path(root)
    return Path(base), credentials, tokenizer_root


def save_launch_record(directory, config, base_dir, form_credential_names=(), tokenizer_root=None):
    credentials = {name: value for name in sorted(_credential_names(config).intersection(form_credential_names))
                   if (value := credential(name)) is not None}
    options = {"base_dir": str(base_dir.resolve()), "credentials": credentials}
    if tokenizer_root is not None:
        options["tokenizer_root"] = str(tokenizer_root.resolve())
    replay = {REPLAY_FIELD: options, **config}
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write("# 私有启动快照，可能包含凭据。运行：perf-benchmark run launch.yaml\n")
            yaml.safe_dump(replay, stream, allow_unicode=True, sort_keys=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / LAUNCH_FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
