"""Check Observation service readiness or configured Ascend HBM metrics."""

import argparse
import math
import os
import re
from urllib.parse import urlsplit
from urllib.request import urlopen

MINIMAL = (
    (12345, "/-/ready"),
    (9090, "/-/ready"),
    (3200, "/ready"),
)
FULL = (
    *MINIMAL,
    (3100, "/ready"),
    (4040, "/ready"),
)
ASCEND_SAMPLE = re.compile(
    r'(machine_npu_nums|npu_chip_info_utilization|npu_chip_info_hbm_used_memory)'
    r'(\{.*\})?\s+(\S+)(?:\s+\d+)?'
)
NPU_ID = re.compile(r'(?:\{|,)\s*id="([^"]+)"\s*[,}]')


def endpoints(profile=None, *, grafana=True):
    selected = profile if profile is not None else os.environ.get("OBSERVATION_PROFILE") or "minimal"
    if selected == "direct":
        return ((9090, "/-/ready"),)
    if selected == "minimal":
        checks = MINIMAL
    elif selected == "full":
        checks = FULL
    else:
        raise ValueError("OBSERVATION_PROFILE must be minimal, full or direct")
    return checks + ((3000, "/grafana/api/health"),) if grafana else checks


def check(profile=None):
    grafana = os.environ.get("OBSERVATION_GRAFANA_ENABLED", "true") == "true"
    for port, path in endpoints(profile, grafana=grafana):
        try:
            with urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
                if response.status != 200:
                    raise RuntimeError(f"Service on port {port} is not ready")
        except OSError as exc:
            raise RuntimeError(f"Service on port {port}: {exc}") from exc


def check_ascend_hbm(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or (
        parsed.username is not None or parsed.query or parsed.fragment
    ):
        raise ValueError("Expected a full Ascend /metrics URL without credentials, query, or fragment")
    counts = set()
    cards = {"npu_chip_info_utilization": set(), "npu_chip_info_hbm_used_memory": set()}
    try:
        with urlopen(url, timeout=5) as response:
            for line in response:
                match = ASCEND_SAMPLE.fullmatch(line.decode("utf-8", errors="replace").strip())
                if match is None:
                    continue
                metric, labels, raw = match.groups()
                try:
                    value = float(raw)
                except ValueError:
                    continue
                if not math.isfinite(value) or value < 0:
                    continue
                if metric == "machine_npu_nums":
                    counts.add(value)
                elif device := NPU_ID.search(labels or ""):
                    cards[metric].add(device[1])
    except OSError as exc:
        raise RuntimeError(f"Cannot read Ascend metrics from {url}: {exc}") from exc
    utilization, hbm = cards.values()
    if not utilization or counts != {len(utilization)} or hbm != utilization:
        raise RuntimeError(f"Ascend HBM check failed for {url}: Exporter reports {sorted(counts)} devices, "
                           f"{len(utilization)} with utilization and {len(hbm)} with HBM. "
                           "Enable the hbm group in metricConfiguration.json and verify every card.")
    return len(hbm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ascend-hbm", metavar="METRICS_URLS")
    args = parser.parse_args()
    try:
        if args.ascend_hbm is None:
            check()
        else:
            urls = args.ascend_hbm.split()
            if not urls:
                raise ValueError("Expected at least one Ascend /metrics URL")
            for url in urls:
                print(f"Ascend HBM ready: {check_ascend_hbm(url)} cards at {url}")
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
