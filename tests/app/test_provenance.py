"""Run provenance recorded on evidence.conditions and shown in the HTML report."""
import json
import socket
import subprocess
from pathlib import Path

import pytest

from tests.request_hooks import request_parameters

from perf_benchmark.app.evidence import conditions
from perf_benchmark.plugins.exporter.html import HtmlExporter, parse_settings

from tests.app.test_experiments import config


FAKE_KEY = "sk-test-FAKEKEY123"
PEM = "-----BEGIN PRIVATE KEY-----\nMIIBFAKE\n-----END PRIVATE KEY-----"
_REPO = Path(__file__).resolve().parents[2]


def test_tool_git_sha_and_hostname_are_observed():
    result = conditions(config(), {})
    git = result["conditions"]["tool_git_sha"]
    host = result["conditions"]["hostname"]
    expected = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=_REPO, text=True,
    ).strip().lower()
    assert git["status"] == "observed"
    assert git["value"]["long"] == expected
    assert git["value"]["short"] == expected[:12]
    assert host == {"value": socket.gethostname(), "status": "observed"}


def test_missing_git_is_unknown_and_does_not_fail(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr("perf_benchmark.app.evidence.subprocess.run", missing)
    result = conditions(config(), {})
    assert result["conditions"]["tool_git_sha"] == {
        "value": None, "status": "unknown", "reason": "git_not_installed",
    }


def test_git_rev_parse_failure_is_unknown(monkeypatch):
    def failed(*args, **kwargs):
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="fatal: not a git repository")

    monkeypatch.setattr("perf_benchmark.app.evidence.subprocess.run", failed)
    result = conditions(config(), {})
    row = result["conditions"]["tool_git_sha"]
    assert row["status"] == "unknown" and row["value"] is None
    assert row["reason"] == "git_rev_parse_failed"
    assert "not a git repository" not in json.dumps(result)


def test_hostname_failure_is_unknown_and_does_not_fail(monkeypatch):
    def broken():
        raise OSError("hostname unavailable")

    monkeypatch.setattr("perf_benchmark.app.evidence.socket.gethostname", broken)
    result = conditions(config(), {})
    assert result["conditions"]["hostname"] == {
        "value": None, "status": "unknown", "reason": "hostname_unavailable",
    }


def test_fingerprint_stays_unknown_until_one_profile_string_is_observed():
    from perf_benchmark.app.evidence import fingerprint_condition

    absent = conditions(config(), {})["conditions"]["tokenizer_fingerprint"]
    assert absent["status"] == "unknown" and absent["value"] is None
    assert absent["reason"] == "tokenizer_fingerprint_not_observed"
    assert fingerprint_condition(["abc123"]) == {"value": "abc123", "status": "observed"}
    assert fingerprint_condition(["abc123", "abc123"])["value"] == "abc123"
    conflict = fingerprint_condition(["one", "two"])
    assert conflict == {
        "value": None, "status": "unknown", "reason": "conflicting_tokenizer_fingerprints",
    }


def test_tokenizer_version_reads_class_without_loading_tokenizer(tmp_path, monkeypatch):
    directory = tmp_path / "tokenizer"
    directory.mkdir()
    (directory / "tokenizer_config.json").write_text(json.dumps({
        "tokenizer_class": "PreTrainedTokenizerFast",
    }))

    def refuse(*args, **kwargs):
        raise AssertionError("local tokenizer must not be loaded for provenance")

    monkeypatch.setattr("perf_benchmark.core.tokenization.ModelTokenizer.__init__", refuse)
    value = config()
    value["pipeline"]["loader"]["plugin"] = "local-files"
    value["pipeline"]["normalization"]["settings"] = {"tokenizer_path": "tokenizer"}
    version = conditions(value, {}, tmp_path)["conditions"]["tokenizer_version"]
    assert version == {"value": "PreTrainedTokenizerFast", "status": "observed"}
    missing = conditions(config(), {})["conditions"]["tokenizer_version"]
    assert missing["status"] == "unknown" and missing["value"] is None
    assert missing["reason"] == "tokenizer_version_not_observed"


def test_server_version_and_launch_args_are_declared_or_explicitly_unknown():
    absent = conditions(config(), {})["conditions"]
    assert absent["server_version"] == {"value": None, "status": "unknown"}
    assert absent["launch_args"] == {"value": None, "status": "unknown"}
    declared = conditions(config(), {
        "server_version": "vllm-0.6.3", "launch_args": "vllm serve demo",
    })["conditions"]
    assert declared["server_version"] == {"value": "vllm-0.6.3", "status": "declared"}
    assert declared["launch_args"] == {"value": "vllm serve demo", "status": "declared"}
    with pytest.raises(ValueError):
        conditions(config(), {"server_version": ""})
    with pytest.raises(ValueError):
        conditions(config(), {"launch_args": ["vllm", "serve"]})


class _ReportReader:
    location = "/tmp/results.db"

    def __init__(self, evidence):
        self.evidence = evidence

    def measurements(self, run_id, **kwargs):
        return {"evidence": self.evidence}

    def trials(self, run_id):
        return ()

    def sweep_records(self, run_id):
        return ()

    def summary(self, run_id):
        return {"name": "provenance", "status": "succeeded"}

    def iter_summary_records(self, run_id):
        return iter(())


async def test_planted_secrets_are_absent_from_evidence_and_html(tmp_path, stage_context):
    value = config()
    settings = value["pipeline"]["executor"]["settings"]
    settings["base_url"] = f"http://user:{FAKE_KEY}@127.0.0.1:9/v1"
    settings["extra_headers"] = {"Authorization": f"Bearer {FAKE_KEY}"}
    request_parameters(value, temperature=0, api_key=FAKE_KEY, pem=PEM)
    value["pipeline"]["loader"]["settings"]["token"] = FAKE_KEY
    value["pipeline"]["loader"]["settings"]["data_files"] = [
        f"https://user:{FAKE_KEY}@example.test/data?token={FAKE_KEY}",
    ]
    value["pipeline"]["normalization"]["settings"]["private_key"] = PEM
    evidence = conditions(value, {
        "deployment": PEM,
        "server_version": "vllm-0.6.3",
        "launch_args": f"vllm serve --api-key {FAKE_KEY}",
    })
    path = tmp_path / "report.html"
    await HtmlExporter(parse_settings({"output": str(path)})).export(
        "r", _ReportReader(evidence), stage_context("exporter"),
    )
    blob = json.dumps(evidence) + path.read_text()
    for secret in (FAKE_KEY, "BEGIN PRIVATE KEY", f"user:{FAKE_KEY}", "Bearer ", "Authorization"):
        assert secret not in blob
    assert "实验条件" in path.read_text()
    assert "tool_git_sha" in path.read_text()
    assert "hostname" in path.read_text()
    assert "server_version" in path.read_text()
    assert "launch_args" in path.read_text()
    assert evidence["conditions"]["launch_args"]["reason"] == "secret_redacted"
    assert evidence["conditions"]["deployment"]["status"] == "unknown"
