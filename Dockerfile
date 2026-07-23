FROM python:3.11-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_DEFAULT_TIMEOUT=900 \
    PIP_RETRIES=20 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PERF_OUTPUT_DIR=/data/output \
    PERF_LOG_DIR=/data/logs

WORKDIR /app

RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /data/output /data/logs \
    && chown -R appuser:appuser /data

COPY pyproject.toml README.md ./

# Keep large architecture-specific wheels in separate Docker layers. A transient
# download failure then retries only the affected group instead of the complete
# runtime dependency set.
RUN python -m pip install --no-cache-dir "pyarrow>=15"
RUN python -m pip install --no-cache-dir numpy pandas "openpyxl>=3.1"
RUN python -m pip install --no-cache-dir \
    aiohttp ijson "pydantic>=2" "rich>=13" toml
RUN python -m pip install --no-cache-dir \
    "transformers>=4.40" "tiktoken>=0.7" "datasets>=2.19" "pymysql>=1.1"

COPY perf_benchmark ./perf_benchmark
COPY examples ./examples
COPY perf_benchmark/repository ./repository
RUN test -f perf_benchmark/repository/tokenizer/index.json \
    && test -f perf_benchmark/repository/tokenizer/deepseek-v4/tokenizer.json \
    && test -f perf_benchmark/repository/tokenizer/kimi-k2-5/tool_declaration_ts.py \
    && test -f perf_benchmark/repository/datasets/pg1184.txt \
    && test -f perf_benchmark/repository/datasets/shakespeare.txt \
    && test -f repository/datasets/pg1184.txt \
    && test -f repository/datasets/shakespeare.txt \
    && test -f examples/README.md
RUN python -m pip install --no-cache-dir --no-deps .

USER appuser
VOLUME ["/data"]
ENTRYPOINT ["perf-benchmark"]
CMD ["--help"]
