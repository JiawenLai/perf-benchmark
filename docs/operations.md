# 运行与部署

## Web 控制面

```bash
uv run perf-benchmark web --host 127.0.0.1 --port 8765
```

默认状态目录 `.perf-benchmark-web`。Web worker 使用同一套 `WorkloadPreparer`、`ExecutionPlan` 和结果链路。

## TUI 与观测

```bash
uv run perf-benchmark tui --config case.yaml
uv run perf-benchmark observe --url http://127.0.0.1:9108/metrics
```

`tui` 需 TTY；启动后先打印 logo。非 UTF-8 或 `PERF_TUI_ASCII=1` 时打印 `perf-benchmark`。`observe` 只 scrape `/metrics`，Exposition 未开则失败。

## 日志

全部子命令支持 `--debug`、`--log-file`、`--log-max-bytes`、`--log-backup-count`。`PERF_LOG_DIR` 改变默认日志目录。日志会脱敏；不要打印 prompt、响应正文或 token。

## Docker

镜像 entrypoint 已是 `perf-benchmark`（版本 `0.4.0`）。配置和源数据只读挂载；prepared、日志和结果必须可写。

```bash
docker build -t perf-benchmark:0.4.0 .
docker run --rm \
  -e PERF_TARGET_API_KEY \
  -v "$PWD:/work:ro" \
  -v "$PWD/.perf-benchmark-data:/data" \
  perf-benchmark:0.4.0 \
  run --config /work/case.yaml \
  --set plugins.0.config.work_dir=/data/work \
  --set benchmark.fact_store.database=/data/results.db
```

容器默认识别 `PERF_OUTPUT_DIR=/data/output`、`PERF_LOG_DIR=/data/logs`、`PERF_RESOURCE_CACHE=/data/resources`。目标服务在宿主机时加 `--add-host host.docker.internal:host-gateway`，并把 `base_url` 指到该主机。

## Helm

Chart 在 `helm/perf-benchmark`。默认 toolbox Pod（`sleep infinity`）加 PVC，复制配置后再 `kubectl exec` 跑 CLI。

```bash
helm upgrade --install perf-benchmark ./helm/perf-benchmark \
  -f ./helm/perf-benchmark/values-amd64.yaml
```

ARM64 用 `values-arm64.yaml`。生产环境应设置镜像仓库、资源、storage class 和 `envFromSecret`。卸载不会自动删 PVC。

## 可选依赖

```bash
uv sync --extra tokenizers    # tokenizers / Hugging Face tokenizer download
uv sync --extra huggingface   # Hugging Face datasets
uv sync --extra mysql         # MySQL sink / sync
uv sync --extra datasets      # 发行环境的 XLSX 等
```

## 故障定位

1. `run --help-config` 核对字段。
2. `stats --config ...` 单独验证准备。
3. 核对 Profile 与 protocol 的 input capability。
4. 核对 work dir、SQLite、exporter output 可写。
5. `--debug` 看脱敏堆栈。
6. 客户端不健康时先看 event-loop lag、CPU/RSS、连接、feed starvation 和 result queue。
