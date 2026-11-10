# 本地语料资源

此目录用于本地维护外部语料，正文不纳入 Git，也不随 Python wheel 打包。当前保留的历史副本为：

| 文件 | 来源记录 | 版本状态 |
| --- | --- | --- |
| `pg1184.txt` | Project Gutenberg PG 1184，The Count of Monte Cristo | 原始下载版本未核实 |
| `shakespeare.txt` | 旧 benchmark 的 Shakespeare 语料 | 获取来源和版本未核实 |

原件保留在本地，逐文件 SHA256 见 [资源清单](../resources.sha256)。哈希用于核对历史副本，不证明下载来源或上游 revision。它们是可选外部资源，普通测试不依赖这两份正文。

加载和离线生成按当前 [离线负载文档](../../docs/offline-workloads.md)配置实际数据路径与支持的格式。文件管理边界见 [本地资源说明](../README.md)和 [Git 文件边界](../../docs/git-tracking.md)。

Normalization CLEAR 语料也放在此目录。Mac 上的归档 SoT 是 `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`。其它环境使用仓库内相对路径 `repository/datasets/`，或部署时配置的等价目录。正文不纳入 Git。2026-10-27 的 `frames`、`longwriter`、`helpsteer3`、`cruxeval`，2026-10-28 的 `aimo_validation_aime`、`codeforces`、`aya`，以及 2026-11-08 的 `openthoughts`、`openr1_math`、`opencodereasoning`、`opencode_instruct`，2026-11-09 的 `agenttrove`、`pubmedqa`、`chinese_r1`、`qasper`、`codefeedback`，见 [数据集 Normalization 目录](../../docs/dataset-plugins.md)。真实下载在 Mac 上执行，并用各插件的 split、`max_rows`、`max_description_chars`、`max_context_chars`、`max_osl`、`difficulty`、`domain` 或 `lang` 取子集。2026-11-08 那四个插件的下载还要 `PERF_BENCHMARK_DIG_2026_11_08_DOWNLOAD=1`，2026-11-09 这五个还要 `PERF_BENCHMARK_DIG_2026_11_09_DOWNLOAD=1`，且默认只在 Darwin 上打开，避免 CI 访问 Hub。`examples/data/` 里的 JSONL fixture 只覆盖字段映射，不是 CLEAR 的唯一语料。
