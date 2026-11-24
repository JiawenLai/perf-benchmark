## 输入与适配

将上游 Git LFS 的实际 JSONL 文件下载到本地。准备 YAML 使用 `source: qwen-bailian`，配置源文件、版本和目标 tokenizer，然后运行 `perf-benchmark dataset prepare-trace`。选择产出的 `data.parquet`。轨迹保留相对时间与 16-token hash 前缀结构。

生成 Parquet 的步骤与配置见[生产轨迹准备](../production-traces.md#准备与运行)。

## 上游发布说明

[发布者资料](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon)。
