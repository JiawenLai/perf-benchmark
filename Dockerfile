FROM python:3.11-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10 \
    PERF_OUTPUT_DIR=/data/output \
    PERF_LOG_DIR=/data/logs

WORKDIR /app

RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /data/output /data/logs \
    && chown -R appuser:appuser /data

COPY pyproject.toml README.md ./
COPY perf_benchmark ./perf_benchmark
RUN test -f perf_benchmark/repository/tokenizer/index.json \
    && test -f perf_benchmark/repository/tokenizer/deepseek-v4/tokenizer.json \
    && test -f perf_benchmark/repository/tokenizer/kimi-k2-5/tool_declaration_ts.py
RUN python -m pip install --no-cache-dir --timeout 300 --retries 10 ".[datasets,tokenizers,huggingface,mysql]"

USER appuser
VOLUME ["/data"]
ENTRYPOINT ["perf-benchmark"]
CMD ["--help"]
