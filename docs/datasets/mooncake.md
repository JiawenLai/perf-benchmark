## 输入与适配

在 Mooncake FAST’25 发布目录下载 conversation、toolagent 或 synthetic 的 JSONL。准备配置使用 `source: mooncake`，运行 `perf-benchmark dataset prepare-trace` 生成 Parquet，再按请求时间线回放。该来源的时间单位是毫秒，块 hash 为 512 tokens。

生成 Parquet 的步骤与配置见[生产轨迹准备](../production-traces.md#准备与运行)。

## 上游发布说明

[发布者资料](https://github.com/kvcache-ai/Mooncake/tree/7faef38bc5e62460d7a6ece2711864c45c18043c/FAST25-release/traces)。
