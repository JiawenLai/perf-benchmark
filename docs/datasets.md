# 数据集

数据进入运行时前必须经过固定流水线：

```text
Source -> Loader Plugin（统一 Registry，按 path 自动选择）
       -> InputBatch -> Normalizer（由 Dataset Plugin 选定）
       -> Sample -> Corpus
       -> Workload View -> Selection -> Prepared Workload -> Trial Allocation
```

## 数据源与 Loading

本地文件、同格式目录、Hub URI。内置格式：JSON、JSONL、CSV、XLSX、Parquet、Arrow。
Loader Plugin 与其他插件一样由统一 `PluginRegistry` 发现，再按后缀或 Hub URI 自动选择。
Hugging Face 需 `datasets` extra；ModelScope 需对应 SDK。Hub locator：`owner/name`、
`hf://owner/name`、`modelscope://owner/name`，`@revision` 可选。

```yaml
plugins:
  - name: hub-corpus
    plugin: gsm8k-dataset
    config:
      path: openai/gsm8k
      split: test
      work_dir: work/gsm8k
```

本地文件只需 `path`（加 Plugin 自带的可选 `settings`）；`split` 会被忽略。插件配置
**不写** `profile:` / `format:`。工厂只编译 `path` / `split` / `settings`，不读源、不跑归一化。

| 数据形状 | Dataset Plugin |
| --- | --- |
| OpenAI messages | `openai-messages-dataset` |
| 多轮 conversation | `openai-conversation-dataset` |
| completions / embeddings / rerank / audio | `openai-*-dataset` |
| 生产 trace | `production-trace-dataset` |
| SWE agent trace | `swe-dataset` |
| 公开语料 | `openqa-dataset`、`gsm8k-dataset`、`sharegpt-dataset` 等 |
| 临时字段映射 | `field-map-dataset` |
| 无源合成 | `generated-dataset`（禁止 `path`） |

完整名单见 [功能清单](features.md)。

## request view 与 session view

独立请求把每个候选当作单 Turn Sequence。Session 模式要求 Normalizer 给出 membership 与
Turn order。多轮切到 request view 时，以 Normalizer 声明的 projection 为准。Selection 接受或
拒绝完整 Execution Sequence，不会裁掉中间 Turn。

## 合成数据

```yaml
plugins:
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

`empirical-random` 从真实数据学习有限特征；`text-token-random` 从文本 token source 生成（对应形状的 Dataset Plugin + `path` + `generation`）。

## 有界内存和缓存

Loader 分批产出 `InputBatch`，Normalizer 流式产出 `Sample`，`CorpusEngine` 发布 Parquet
Corpus。`memory_budget_mb`、`prefetch_units`、`prefetch_mb` 控制边界。`cache_policy: reuse`
复用身份匹配的 Corpus；`run-scoped` 为本次 Run 单独准备。cache identity 含来源、配置、
seed、Normalizer 和 tokenizer；不匹配即重准备。
