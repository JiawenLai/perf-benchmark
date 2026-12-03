ARG PYTHON_IMAGE=python:3.12.11-slim-bookworm
ARG RUST_IMAGE=rust:1.87.0-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.8.15
ARG NODE_IMAGE=node:24.15.0-bookworm-slim
FROM ${NODE_IMAGE} AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --omit=peer
COPY frontend ./
COPY README.md /build/README.md
COPY docs/*.md /build/docs/
COPY docs/research/*.md /build/docs/research/
COPY docs/datasets/*.md /build/docs/datasets/
COPY docs/site /build/docs/site
COPY examples/*.yaml /build/examples/
COPY examples/README.md /build/examples/README.md
COPY examples/scenarios/README.md /build/examples/scenarios/README.md
COPY examples/corpus/*.yaml /build/examples/corpus/
COPY examples/workbench/*.yaml /build/examples/workbench/
COPY examples/observation/observe.yaml examples/observation/ollama.yaml /build/examples/observation/
COPY perf_benchmark/plugins/saver/sqlite/schema.py /build/perf_benchmark/plugins/saver/sqlite/schema.py
COPY perf_benchmark/app/result_labels.json /build/perf_benchmark/app/result_labels.json
COPY perf_benchmark/app/credential_patterns.json /build/perf_benchmark/app/credential_patterns.json
COPY perf_benchmark/app/scenario_templates/*.yaml /build/perf_benchmark/app/scenario_templates/
RUN npm run build
FROM ${RUST_IMAGE} AS rust
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE} AS builder
COPY --from=rust /usr/local/cargo /usr/local/cargo
COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=uv /uv /usr/local/bin/uv
# datasets is locked to a Git revision, so uv needs Git in the build stage.
RUN apt-get update && apt-get install -y --no-install-recommends build-essential ca-certificates git \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/opt/venv/bin:/usr/local/cargo/bin:$PATH" \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 \
    UV_HTTP_TIMEOUT=180 \
    CARGO_HOME=/usr/local/cargo RUSTUP_HOME=/usr/local/rustup
WORKDIR /opt/perf-benchmark
COPY pyproject.toml uv.lock README.md ./
COPY .build/benchmark-hub ./.build/benchmark-hub
COPY scripts/check-benchmark-hub.py ./scripts/check-benchmark-hub.py
RUN python3 scripts/check-benchmark-hub.py
# Cache third-party downloads across builds. The application wheel is rebuilt
# after copying the current source and frontend, outside this cache.
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    uv sync --locked --no-dev --extra observation --extra production-traces \
    --group gpu-deploy --no-install-project
COPY perf_benchmark ./perf_benchmark
COPY --from=frontend /build/perf_benchmark/app/workbench ./perf_benchmark/app/workbench
COPY deploy/benchmark/aarch64-cargo-config.toml /tmp/aarch64-cargo-config.toml
RUN if [ "$(uname -m)" = aarch64 ]; then printf '\n' >> /usr/local/cargo/config.toml; cat /tmp/aarch64-cargo-config.toml >> /usr/local/cargo/config.toml; fi \
    && uv pip install --python /opt/venv/bin/python --no-deps .
COPY deploy/benchmark/sve-probe.c /tmp/sve-probe.c
RUN if [ "$(uname -m)" = aarch64 ]; then gcc -O2 -o /opt/sve-probe /tmp/sve-probe.c; \
    else printf '#!/bin/sh\nexit 0\n' > /opt/sve-probe; fi \
    && chmod 755 /opt/sve-probe

FROM ${PYTHON_IMAGE}
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/sve-probe /opt/perf-benchmark/sve-probe
COPY examples /opt/perf-benchmark/examples
COPY repository /opt/perf-benchmark/repository
COPY deploy/gpu /opt/perf-benchmark/deploy/gpu
COPY deploy/benchmark/openssl_armcap.py /opt/perf-benchmark/deploy/benchmark/openssl_armcap.py
COPY deploy/benchmark/check_native_extension.py /opt/perf-benchmark/deploy/benchmark/check_native_extension.py
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOME=/work XDG_CACHE_HOME=/work/cache HF_HOME=/work/cache/huggingface \
    TARGETARCH=${TARGETARCH}
RUN python -c 'import pathlib, shutil, sysconfig; pure=pathlib.Path(sysconfig.get_path("purelib")); shutil.copy("/opt/perf-benchmark/deploy/benchmark/openssl_armcap.py", pure/"openssl_armcap.py"); (pure/"sitecustomize.py").write_text("import openssl_armcap\nopenssl_armcap.configure()\n")' \
    && python /opt/perf-benchmark/deploy/benchmark/check_native_extension.py \
    && python -c 'import paramiko, scipy, PIL' \
    && mkdir -p /work/cache /work/targets /work/results /work/logs /work/config /work/datasets /work/tokenizer \
    && mkdir -p /work/cache/perf-benchmark/result-sealing \
    && mkdir -p /opt/perf-benchmark/deploy/observation \
    && ln -s /work/targets /opt/perf-benchmark/deploy/observation/targets \
    && mkdir -p /opt/perf-benchmark/examples/scenarios/debug \
    && chmod -R a+rwX /work /opt/perf-benchmark/examples/scenarios/debug
WORKDIR /work
USER 10001:10001
CMD ["sleep", "infinity"]
