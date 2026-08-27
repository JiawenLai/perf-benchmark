# 数据集

数据进入运行时前必须经过固定流水线：

```text
Source -> Loader（固定 Module，按 path 自动识别）
       -> Chassis Profile Normalizer（由 Dataset Plugin 身份绑定）
       -> Canonical Dataset
       -> Workload View -> Selection -> Prepared Workload -> Trial Allocation
```

## 数据源与 Loading

支持本地文件、同格式目录以及 Hub URI。内置格式是 JSON、JSONL、CSV、XLSX、Parquet 和 Arrow。
**格式与 Loader 不对外配置 Activation**：底座发现全部 Loader Plugin，按 `path` 后缀或 Hub URI **自动分派**。Hugging Face / ModelScope 亦为 Loader Plugin。

Hub 示例：

```yaml
benchmark:
  fact_store:
    database: results/gsm8k.db
activations:
  - name: hub-corpus
    plugin: gsm8k-dataset
    config:
      path: hf://namespace/dataset
      split: train
      work_dir: work/gsm8k
```

Hugging Face 需要安装 `datasets` 可选依赖；ModelScope 需要运行环境提供对应 SDK。
Hub locator 可用 `owner/name`、`hf://owner/name` 或 `modelscope://owner/name`；`@revision` 可选。

## Dataset Plugin = 一种数据形状

每个源数据集形状对应一个 Dataset Plugin 身份（`plugins/dataset/registry.py` 从 Chassis Profile 目录自动注册；不必一形状一子目录）。
Plugin 身份即 Profile 绑定；Activation **不写** `profile:` / `format:`。
工厂只编译 `path` / `split` / `settings` → `DatasetConfig`，**不读源、不跑归一化**。

| 数据形状 | Dataset Plugin |
| --- | --- |
| OpenAI messages 请求记录 | `openai-messages-dataset` |
| OpenAI 多轮 conversation | `openai-conversation-dataset` |
| completions / embeddings / rerank / audio | `openai-*-dataset` |
| 生产调用 trace | `production-trace-dataset` |
| SWE agent trace | `swe-dataset` |
| 公开数据集 | `openqa-dataset`、`gsm8k-dataset`、`sharegpt-dataset` 等 |
| 临时字段映射 | `field-map-dataset`（`settings.prompt` 等） |
| 无源合成 | `generated-dataset` |

```yaml
activations:
  - name: hub-corpus
    plugin: gsm8k-dataset
    config:
      path: openai/gsm8k
      split: test
      work_dir: work/gsm8k
```

本地文件只需 `path`（+ Plugin 自带的可选 `settings`）；`split` 会被忽略。

Profile Normalizer（Chassis `datasets.preparation.profiles`）把来源字段转换成统一的 chat、completion、embedding、rerank 或 audio
`CanonicalWorkloadRecord`，并声明是否支持 independent request、Session 和媒体。
完整名称见 [功能清单](features.md)。

## request view 与 session view

- 独立请求模式把每个候选作为单 Turn Execution Sequence。
- Session 模式要求 Profile 给出明确的 Session membership 和 Turn order。
- 多轮数据切到 request view 时，以 Profile 声明的 request projection 为准，不由 runtime 猜最后一轮。
- Selection 始终接受或拒绝完整 Execution Sequence，不会裁掉 Session 中间 Turn。

## 合成数据

无源合成使用 `generated-dataset`（禁止 `path`）：

```yaml
benchmark:
  fact_store:
    database: results/generated.db
activations:
  - name: generated-corpus
    plugin: generated-dataset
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

`empirical-random` 从真实数据学习有限样本特征；`text-token-random` 从文本 token source 生成
（仍选对应形状的 Dataset Plugin，并配置 `path` + `generation`）。

## 有界内存和缓存

- Loader 分批产出 Arrow batch，不要求把源数据一次性放入 Python list。
- `memory_budget_mb`、`prefetch_units`、`prefetch_mb` 和媒体限制控制准备与运行边界。
- `cache_policy: reuse` 复用身份匹配的 prepared artifact；`run-scoped` 为本次 Run 单独准备。
- cache identity 包含来源、配置、seed、Profile 和 tokenizer 等关键身份；不匹配即重新准备。
