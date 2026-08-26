# 运行与部署

## Web 控制面

```bash
uv run perf-benchmark web --host 127.0.0.1 --port 8765
```

默认状态目录是 `.perf-benchmark-web`。Web worker 仍使用同一套 `WorkloadPreparer`、`ExecutionPlan` 和结果链路，不是另一套压测实现。

## 日志

所有命令支持：

```bash
--debug
--log-file PATH
--log-max-bytes 10485760
--log-backup-count 5
```

设置 `PERF_LOG_DIR` 可以改变默认日志目录。日志会做秘密脱敏；不要主动打印 prompt、响应正文或 token。

## Docker

```bash
docker build -t perf-benchmark:0.4.0 .
docker run --rm \
  -e PERF_TARGET_API_KEY \
  -v "$PWD:/work:ro" \
  -v "$PWD/.perf-benchmark-data:/data" \
  perf-benchmark:0.4.0 \
  run --config /work/case.yaml \
  --set activations.0.config.work_dir=/data/work \
  --set benchmark.fact_store.database=/data/results.db
```

容器 entrypoint 已经是 `perf-benchmark`。配置和源数据可以只读挂载；prepared、日志和结果目录必须可写。

## Helm

Chart 位于 `helm/perf-benchmark`：

```bash
helm upgrade --install perf-benchmark ./helm/perf-benchmark \
  -f ./helm/perf-benchmark/values-amd64.yaml
```

ARM64 使用 `values-arm64.yaml`。Chart 默认提供持久卷和常驻 toolbox Pod，便于复制配置后执行 CLI。生产环境应显式设置镜像仓库、资源、storage class 和 `envFromSecret`。

## 可选依赖

```bash
uv sync --extra datasets      # XLSX 等数据能力已在 dev 中，运行发行环境按需安装
uv sync --extra tokenizers    # transformers / tiktoken
uv sync --extra huggingface   # Hugging Face datasets
uv sync --extra mysql         # MySQL sink/sync
```

## 故障定位顺序

1. `run --help-config` 确认字段和枚举。
2. `stats --config ...` 单独验证数据准备。
3. 检查 Profile 与 protocol 的 input capability 是否匹配。
4. 检查 work dir、SQLite 和 exporter output 是否可写。
5. 使用 `--debug` 查看脱敏堆栈。
6. 客户端健康不达标时，先看 event-loop lag、CPU/RSS、连接获取、feed starvation 和 result queue diagnostics。
