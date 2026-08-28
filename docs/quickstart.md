# 快速开始

用 OpenAI Chat 兼容服务跑通：数据准备 → 压测 → SQLite 事实 → HTML 导出。

## 1. 安装

```bash
uv sync
uv run perf-benchmark --version
```

## 2. 数据

`requests.jsonl`：

```jsonl
{"id":"q1","messages":[{"role":"user","content":"用一句话解释什么是吞吐量"}]}
{"id":"q2","messages":[{"role":"user","content":"用一句话解释什么是延迟"}]}
```

## 3. Benchmark Definition

`case.yaml`。相对路径以该文件目录为基准。鉴权不写 YAML：

```yaml
benchmark:
  seed: 2024
  fact_store:
    database: results/demo.db

activations:
  - name: demo-corpus
    plugin: openai-messages-dataset
    config:
      path: requests.jsonl
      work_dir: work/demo

  - name: demo-selection
    plugin: selection

  - name: demo-load
    plugin: fixed-concurrency
    config:
      concurrency: 4
      measured_candidates_count: 100
      warmup:
        kind: disabled

  - name: demo-api
    plugin: openai-chat
    config:
      base_url: http://127.0.0.1:8000
      model: your-model
      endpoint: /v1/chat/completions
      stream: true

  - name: demo-html
    plugin: html-exporter
    config:
      output: results/demo.html
```

```bash
export PERF_TARGET_API_KEY='your-api-key'
```

必须恰好一个 dataset、selection、workload、protocol。可选 exporter / reporter / result-sink。

## 4. 运行

```bash
uv run perf-benchmark run --config case.yaml
uv run perf-benchmark tui --config case.yaml
```

`tui` 需 TTY，启动后先打印 logo。退出码：`0` 成功且门禁通过，`2` 输入错误，`3` 门禁未通过，`4` Trial 未成功，`1` 其他错误，`130` 中断。

## 5. 字段目录与导出

```bash
uv run perf-benchmark run --help-config activations
uv run perf-benchmark export --db results/demo.db --run-id RUN_ID --format html --output results/copy.html
```
