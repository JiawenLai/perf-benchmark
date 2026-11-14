ARG PYTHON_IMAGE=python:3.12.11-slim-bookworm
ARG RUST_IMAGE=rust:1.87.0-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.8.15
ARG GO_IMAGE=golang:1.25.1-alpine3.22

FROM ${RUST_IMAGE} AS rust
FROM ${UV_IMAGE} AS uv
FROM ${GO_IMAGE} AS go
FROM ${PYTHON_IMAGE}

COPY --from=rust /usr/local/cargo /usr/local/cargo
COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=go /usr/local/go /usr/local/go
RUN apt-get update && apt-get install -y --no-install-recommends build-essential ca-certificates git \
    && git config --system --add safe.directory /opt/perf-benchmark \
    && rm -rf /var/lib/apt/lists/*

ENV PATH="/opt/venv/bin:/usr/local/cargo/bin:/usr/local/go/bin:$PATH" \
    CARGO_HOME=/usr/local/cargo RUSTUP_HOME=/usr/local/rustup CARGO_NET_OFFLINE=true \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_HTTP_TIMEOUT=120 \
    GOMODCACHE=/opt/go-mod GOCACHE=/tmp/go-build GOTOOLCHAIN=local GOENV=off \
    HOME=/tmp XDG_CACHE_HOME=/tmp/cache HF_HOME=/tmp/cache/huggingface \
    UV_CACHE_DIR=/tmp/uv-cache TMPDIR=/tmp \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /opt/perf-benchmark
COPY --from=cargo_vendor / /opt/cargo-vendor
RUN printf '%s\n' '[source.crates-io]' 'replace-with = "vendored-sources"' '' \
        '[source.vendored-sources]' 'directory = "/opt/cargo-vendor"' \
    > /usr/local/cargo/config.toml
COPY pyproject.toml uv.lock README.md .gitignore ./
COPY .build/benchmark-hub ./.build/benchmark-hub
COPY scripts/check-benchmark-hub.py ./scripts/check-benchmark-hub.py
RUN python3 scripts/check-benchmark-hub.py
COPY perf_benchmark ./perf_benchmark
RUN --mount=type=cache,target=/tmp/uv-cache uv sync --locked --python /usr/local/bin/python3.12 \
        --extra observation --extra test --group dev \
    && python -c 'from pathlib import Path; import perf_benchmark; from perf_benchmark import _native; root = Path("/opt/perf-benchmark/perf_benchmark"); assert Path(perf_benchmark.__file__).resolve().parent == root; assert Path(_native.__file__).resolve().is_relative_to(root); assert _native.now() > 0'
COPY benchmarks/go.mod benchmarks/go.sum ./benchmarks/
ARG GOPROXY=https://proxy.golang.org
RUN cd benchmarks && GOPROXY="${GOPROXY}" go mod download
COPY benchmarks ./benchmarks
RUN mkdir /evidence && chmod 1777 /evidence

USER 10001:10001
RUN python -c 'from perf_benchmark import _native; assert _native.now() > 0' \
    && cargo --version && rustc --version && go version \
    && cd benchmarks \
    && GOPROXY=off go build -mod=readonly -o /tmp/fixture-check client_saturation_server.go \
    && rm -rf /tmp/fixture-check /tmp/go-build
CMD ["python", "-m", "benchmarks.observer_overhead", "--help"]
