# 数据集

数据进入运行时前必须经过固定流水线：

```text
Source -> Loader -> Dataset Profile -> Canonical Dataset
       -> Workload View -> Selection -> Prepared Workload -> Trial Allocation
```

## 数据源

支持本地文件、同格式目录以及 Hub URI。内置格式是 JSON、JSONL、CSV、XLSX、Parquet 和 Arrow。

Hub 示例：

```yaml
benchmark:
  fact_store:
    database: results/gsm8k.db
activations:
  - name: hub-corpus
    plugin: builtin/jsonl-dataset
    config:
      path: hf://namespace/dataset
      profile: gsm8k
      work_dir: work/gsm8k
```

Hugging Face 需要安装 `datasets` 可选依赖；ModelScope 需要运行环境提供对应 SDK。

## 三层扩展

| 层 | 何时新增 |
| --- | --- |
| Dataset Plugin（`plugins/dataset/`） | 新的格式族 Activation UX，不是一个命名语料一个 Plugin |
| Dataset Compatibility Profile | 新的来源字段语义；Preparation 之后只剩 Canonical Dataset |
| Dataset Preset | 命名捷径：编译期补全缺省的 `path` / `profile` |

## Dataset Preset

Preset 不是 Plugin，也不是 Profile。它在编译 `DatasetConfig` 时展开，不读源文件。显式 `path` 和 `profile` 覆盖 Preset 默认值。v1 种子没有默认 Hub 路径，仍须提供 `path`：

```yaml
activations:
  - name: hub-corpus
    plugin: builtin/jsonl-dataset
    config:
      preset: gsm8k
      path: hf://namespace/dataset
      work_dir: work/gsm8k
```

内置 Preset 名称见 [功能清单](features.md)。

## Dataset Profile

Profile 把来源字段转换成统一的 chat、completion、embedding、rerank 或 audio 输入，并声明是否支持 independent request、Session 和媒体。Profile 必须显式配置；`profile: auto` 已移除。

常用选择：

| 数据形状 | Profile |
| --- | --- |
| OpenAI messages 请求记录 | `openai-messages` |
| OpenAI 多轮 conversation | `openai-conversation` |
| completions / embeddings / rerank / audio | 对应 `openai-*` Profile |
| 生产调用 trace | `production-trace` |
| SWE agent trace | `swe` |
| 公开数据集 | `openqa`、`gsm8k`、`sharegpt-*` 等内置 Profile |

完整名称见 [功能清单](features.md)。

## request view 与 session view

- 独立请求模式把每个候选作为单 Turn Execution Sequence。
- Session 模式要求 Profile 给出明确的 Session membership 和 Turn order。
- 多轮数据切到 request view 时，以 Profile 声明的 request projection 为准，不由 runtime 猜最后一轮。
- Selection 始终接受或拒绝完整 Execution Sequence，不会裁掉 Session 中间 Turn。

## 合成数据

当 `dataset.generation` 存在时可以不配置 `dataset.path`：

```yaml
benchmark:
  fact_store:
    database: results/generated.db
activations:
  - name: generated-corpus
    plugin: builtin/jsonl-dataset
    config:
      work_dir: work/generated
      tokenizer:
        path: repository/tokenizer/qwen3-5
        source_provider: bundled
      generation:
        kind: tokenizer-random
        input_kind: chat
        count: 10000
        input_tokens:
          distribution: uniform
          min: 512
          max: 2048
        requested_output_tokens:
          distribution: constant
          value: 256
```

`empirical-random` 从真实数据学习有限样本特征；`text-token-random` 从文本 token source 生成。

## 有界内存和缓存

- Loader 分批产出 Arrow batch，不要求把源数据一次性放入 Python list。
- `memory_budget_mb`、`prefetch_units`、`prefetch_mb` 和媒体限制控制准备与运行边界。
- `cache_policy: reuse` 复用身份匹配的 prepared artifact；`run-scoped` 为本次 Run 单独准备。
- cache identity 包含来源、配置、seed、Profile 和 tokenizer 等关键身份；不匹配即重新准备。
