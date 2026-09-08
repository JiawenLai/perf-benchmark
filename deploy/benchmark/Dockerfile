ARG PYTHON_IMAGE=python:3.12.11-slim-bookworm
ARG GO_IMAGE=golang:1.25.1-alpine3.22
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.8.15
FROM ${GO_IMAGE} AS go
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE}
COPY --from=go /usr/local/go /usr/local/go
COPY --from=uv /uv /usr/local/bin/uv
ENV PATH="/opt/venv/bin:/usr/local/go/bin:$PATH" \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 \
    GOMODCACHE=/opt/go-mod GOCACHE=/opt/go-build GOTOOLCHAIN=local \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp HF_HOME=/work/cache/huggingface
WORKDIR /opt/perf-benchmark
COPY pyproject.toml uv.lock README.md ./
COPY perf_benchmark ./perf_benchmark
RUN uv sync --locked --no-dev --extra observation --no-editable
ARG GO_MODULE_PROXY=https://proxy.golang.org
RUN export GOPROXY="$GO_MODULE_PROXY" \
    && cd /tmp \
    && cd "$(python -c 'from pathlib import Path; import perf_benchmark; print(Path(perf_benchmark.__file__).parent / "plugins/executor/openai_chat/go")')" \
    && go mod download && go build -mod=readonly -trimpath -o /tmp/perf-executor . \
    && rm /tmp/perf-executor \
    && mkdir -p /work/cache /work/targets /work/results /work/logs /work/config /work/data /work/tokenizer \
    && chmod -R a+rwX /opt/go-build /work \
    && chmod -R a+rX /opt/go-mod
# Runtime builds the installed worker from the warmed cache, with no Go network fetch.
ENV GOPROXY=off
WORKDIR /work
USER 10001:10001
CMD ["sleep", "infinity"]
