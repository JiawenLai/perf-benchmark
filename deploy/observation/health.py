"""Report readiness only for services started by OBSERVATION_PROFILE."""

import os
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


if __name__ == "__main__":
    try:
        check()
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
