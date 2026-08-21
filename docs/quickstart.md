# 快速开始

下面使用 OpenAI Chat 兼容服务跑通数据准备、压测、SQLite 事实记录和 HTML 导出。

## 1. 安装

```bash
uv sync
uv run perf-benchmark --version
```

## 2. 准备数据

创建 `requests.jsonl`：

```jsonl
{"id":"q1","messages":[{"role":"user","content":"用一句话解释什么是吞吐量"}]}
{"id":"q2","messages":[{"role":"user","content":"用一句话解释什么是延迟"}]}
```

## 3. 创建 Benchmark Definition

创建 `case.yaml`：

```yaml
benchmark:
  seed: 2024
  fact_store:
    database: results/demo.db

activations:
  - name: demo-corpus
    plugin: builtin/jsonl-dataset
    config:
      path: requests.jsonl
      profile: openai-messages
      work_dir: work/demo

  - name: demo-load
    plugin: builtin/fixed-concurrency
    config:
      concurrency: 4
      measured_candidates_count: 100
      warmup:
        kind: disabled

  - name: demo-api
    plugin: builtin/openai-chat
    config:
      base_url: http://127.0.0.1:8000
      model: your-model
      endpoint: /v1/chat/completions
      stream: true

  - name: demo-html
    plugin: builtin/html-exporter
    config:
      output: results/demo.html
```

相对路径以该文件所在目录为基准。鉴权不写入 YAML：

```bash
export PERF_TARGET_API_KEY='your-api-key'
# Or use a deterministic runtime-only pool:
# export PERF_TARGET_API_KEYS='key-a,key-b,key-c'
```

## 4. 运行

```bash
uv run perf-benchmark run --config case.yaml
```

退出码：`0` 成功且质量门禁通过，`2` 输入错误，`3` 门禁未通过，`4` Trial 未成功，`1`
其他运行错误，`130` 用户中断。

## 5. 查询插件与导出

```bash
uv run perf-benchmark run --help-config activations
uv run perf-benchmark export --db results/demo.db --run-id RUN_ID --format html --output results/copy.html
```
