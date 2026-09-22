ARG PYTHON_IMAGE=python:3.12.11-slim-bookworm
ARG RUST_IMAGE=rust:1.87.0-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.8.15
FROM ${RUST_IMAGE} AS rust
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE} AS builder
COPY --from=rust /usr/local/cargo /usr/local/cargo
COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends build-essential ca-certificates \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/opt/venv/bin:/usr/local/cargo/bin:$PATH" \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 \
    CARGO_HOME=/usr/local/cargo RUSTUP_HOME=/usr/local/rustup
WORKDIR /opt/perf-benchmark
COPY pyproject.toml uv.lock README.md ./
COPY perf_benchmark ./perf_benchmark
RUN uv sync --locked --no-dev --extra observation --no-editable

FROM ${PYTHON_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp HF_HOME=/work/cache/huggingface
RUN python -c 'from perf_benchmark import _native; assert _native.now() > 0' \
    && mkdir -p /work/cache /work/targets /work/results /work/logs /work/config /work/data /work/tokenizer \
    && chmod -R a+rwX /work
WORKDIR /work
USER 10001:10001
CMD ["sleep", "infinity"]
