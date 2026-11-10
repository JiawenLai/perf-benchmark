"""Report readiness only for services started by OBSERVATION_PROFILE."""

import os
from urllib.request import urlopen

MINIMAL = (
    (12345, "/-/ready"),
    (9090, "/-/ready"),
    (3200, "/ready"),
    (3000, "/grafana/api/health"),
)
FULL = (
    (12345, "/-/ready"),
    (9090, "/-/ready"),
    (3200, "/ready"),
    (3100, "/ready"),
    (4040, "/ready"),
    (3000, "/grafana/api/health"),
)


def endpoints(profile=None):
    selected = profile if profile is not None else os.environ.get("OBSERVATION_PROFILE") or "minimal"
    if selected == "minimal":
        return MINIMAL
    if selected == "full":
        return FULL
    if selected == "direct":
        return ((9090, "/-/ready"),)
    raise ValueError("OBSERVATION_PROFILE must be minimal, full or direct")


def check(profile=None):
    for port, path in endpoints(profile):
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
