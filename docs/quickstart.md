# 快速开始

下面用一个 OpenAI Chat 兼容服务跑通最小闭环：读取数据、发起压测、保存 SQLite、导出 HTML。

## 1. 安装

要求 Python 3.10+，项目使用 `uv`：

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

`openai-messages` Profile 要求每条记录包含稳定的 `id` 和非空 `messages`。

## 3. 创建 Benchmark Case

创建 `case.yaml`：

```yaml
seed: 2024

target:
  base_url: http://127.0.0.1:8000
  model: your-model
  protocol:
    kind: openai-chat
    endpoint: /v1/chat/completions
    stream: true

dataset:
  path: requests.jsonl
  profile: openai-messages
  work_dir: work/demo

trials:
  kind: closed-loop
  concurrencies: [1, 4]
  measured_candidates_count: 2

warmup:
  kind: disabled

results:
  database: results/demo.db
```

相对路径以配置文件所在目录为基准。鉴权不要写入 YAML；需要时使用环境变量：

```bash
export PERF_TARGET_API_KEY='your-api-key'
```

## 4. 运行

```bash
uv run perf-benchmark run --config case.yaml
```

CLI 退出码：`0` 成功且质量门禁通过，`2` 输入错误，`3` 运行完成但门禁未通过，`4` Trial 未成功，`1` 其他运行错误，`130` 用户中断。

## 5. 查看数据和导出

运行前查看数据分布：

```bash
uv run perf-benchmark stats --config case.yaml --output results/stats.html
```

运行后根据控制台输出的 `run_id` 导出：

```bash
uv run perf-benchmark export \
  --db results/demo.db \
  --run-id RUN_ID \
  --format html \
  --output results/demo.html
```

更多字段不在文档里手工复制，直接查询当前版本：

```bash
uv run perf-benchmark run --help-config
uv run perf-benchmark run --help-config trials
```
