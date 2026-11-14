# 长跑资源与质量验收

`long_run_resources.py` 编排公开 CLI，一次执行预先冻结的单元，保留失败和全部输出。
它生成诊断证据；正式请求事实与指标仍来自每个版本自己的 ResultReader。
`evidence_complete` 只说明本次证据齐全且未越过所声明资源预算，
`performance_passed` 始终为 `null`，不能据此宣布性能或 24 小时稳定性通过。

## 固定输入

在未继续修改的基线和候选 checkout 中分别安装锁定依赖、编译原生扩展并验证。
清理不属于本次实验的工作只能在已有授权范围内执行。固定模型、镜像 digest、
服务参数、设备、客户端、数据集、seed、输出长度及 EOS/stream 条件。
将不含凭据的部署、模型和设备清单保存为 `environment_evidence` 文件。
文件摘要只能证明本地清单未改变；服务部署仍须在每个单元前后现场核对。
配置中的凭据只能引用环境变量，不能内联，日志也不得记录回答正文。

下列 manifest 使用绝对路径；相对路径以 manifest 所在目录为根。
`paths` 是已有或运行时将出现的绝对监控路径，例如质量 spool、SQLite WAL，
`external_pids` 是查询服务/Observation 的进程根 PID，冻结时记录 PID 创建时间。
脚本不停止这些外部进程。每个单元自动设置自己的临时目录，覆盖 Metrics 临时盘。

```json
{
  "version": 1,
  "purpose": "functional",
  "sample_interval_s": 1,
  "datasets": ["/absolute/workload.jsonl"],
  "environment_evidence": ["/absolute/deployment.json"],
  "required_environment": [],
  "cells": [{
    "name": "candidate-concurrency-off",
    "checkout": "/absolute/candidate",
    "python": "/absolute/candidate/.venv/bin/python",
    "config": "/absolute/candidate-off.yaml",
    "engine": "sglang",
    "variant": "candidate",
    "quality": "off",
    "load": {"mode": "concurrency", "target": 2, "duration_s": 30},
    "timeout_s": 180,
    "shutdown_grace_s": 10,
    "paths": {"spool": "/absolute/spool"},
    "external_pids": {},
    "budgets": {
      "rss_bytes": 2147483648,
      "minimum_free_bytes": 10737418240,
      "path_bytes": {"output": 2147483648, "temporary": 1073741824, "spool": 268435456}
    }
  }]
}
```

预算示例不是已验收阈值。执行前按设备容量和固定短测结果确定并记录真实值；
RSS/路径预算只在单元结束时判定，运行中越线不会立即停压，也不是 OS 强制限制。
质量错误数不参与 `evidence_complete` 或首个失败单元的停止判定，须单独检查正式质量汇总。
本入口不包含在线预算监督器。单元超时会先 TERM 整个启动的进程组，
宽限结束再 KILL，并保留部分结果及退出状态。长跑入口在 POSIX 客户端执行；
Windows 被测服务可以继续由远端 Docker 承载。

```bash
uv run python -m benchmarks.long_run_resources freeze /absolute/template.json --output /absolute/frozen.json
uv run python -m benchmarks.long_run_resources run /absolute/frozen.json --output /absolute/new-evidence-directory
```

冻结时校验 YAML 的固定 C/RPS、时长和 quality 模式与 manifest 一致。
执行前后校验数据集、部署清单、配置、Python/Rust 源码、原生扩展、依赖锁和验收脚本摘要。
证据目录必须是新路径；脚本不覆盖、不自动重试，首个失败单元后停止。
`purpose=24h` 要求每个引擎至少包含 baseline/candidate × concurrency/rps 四格，
每格发送时长至少 86,400 秒，还必须留出 drain、质量处理、Metrics/Saver 和封存时间。
四格至少需要 96 小时。短测、生成全天时间戳的 fixture 和重放结果不能替代这四格。

## 读取证据

- `manifest.json`：冻结的全部单元、文件摘要、源版本和预算。
- `report.json` / 每格 `cell.json`：退出/超时/预算/输入漂移、采样峰值、最终正式 Reader 视图。
- 每格 `resources.jsonl`：单调/UTC 时钟、当前进程树 CPU 时间增量、RSS、FD、线程、
  可用平台上的累计读写字节，以及路径逻辑大小、剩余磁盘和采样自身耗时。
- 每格 `stdout.log` / `stderr.log`：原始输出与错误，失败时也保留。
- 每格 `result.sqlite` 及同源 Parquet：正式结果，使用该格 checkout/interpreter 校验 schema、
  全部 summary/details 校验和。基线 schema 由基线 Reader 处理，不修改生产兼容规则。

采样、进程查询或清理遇到异常时，仍写出失败的 `cell.json` 和 `report.json`，
并停止后续单元。`error_type` / `error_phase` 记录主流程异常，`cleanup_error`、
`final_process_error` 和 `final_sample_error` 分别记录清理、最终进程查询和最终采样异常；
这些诊断只保存异常类型与发生阶段，不保存异常消息或 traceback。
`remaining_pids` 只来自最终成功采样；无法取得时为 `null`，不以空列表代替未知。
`last_observed_pids` 保留最近一次成功采样看到的进程，不能证明这些进程仍在运行或已经退出。
只有确认主进程退出、最终未见残留进程且采样与清理证据完整时，`cleanup_confirmed` 才为 `true`。
否则正式 Reader 视图标记为 `unavailable / cleanup_unconfirmed`，避免读取可能仍在写入的结果。

CPU 采样可能漏掉短命子进程；RSS 是采样峰值而非绝对峰值。
macOS 无进程 I/O 计数时明确记录 unavailable。路径大小是逻辑大小，重叠路径不可相加；
目录扫描达到 100,000 文件或权限不足会令证据不完整。
高频监控的开销包含在测量中，脚本不扣除、不重算正式延迟。

先做单次固定短测，按正式完成请求数和真实 ITL 样本数估算 SQLite/WAL、Metrics 临时盘、
质量 spool 与封存同时存在时的空间上界，并保留估算误差及实际峰值。
相同负载对比 off、rules、rules+judge；judge 与被测服务共享 GPU 时单列干扰，
不可把共享算力争用当作纯客户端开销。目标 RPS 下核对全部期望 checker 事实，
缺失、错误、队满或 drain 截止均不算容量满足。

真实模型质量比较使用固定语料入口 `benchmarks.long_run_quality`；
规则、mock 协议检验和真实模型判定分开报告。工具不会把小语料的通过率当成模型质量证明。

## 固定语料检查

内置 `quality-corpus.json` 有 14 条人工标注样例；其中两条语义异常不属于规则适用范围。
先冻结语料、检查器源码与 judge 配置，再执行一次。下面只运行规则与本机 gold-replay HTTP
fixture，不调用外部模型；`endpoint`、`model` 和超时仍须显式提供以冻结完整配置。

```bash
uv run python -m benchmarks.long_run_quality freeze --output /absolute/quality-mock.json --modes rules mock --endpoint http://127.0.0.1:1/judge --model fixture --timeout-seconds 2
uv run python -m benchmarks.long_run_quality run --manifest /absolute/quality-mock.json --output /absolute/new-quality-mock-evidence
```

真实 judge 使用另一个 manifest，显式选择 `--modes rules mock real` 并提供实际服务的
`--endpoint`、`--model`、`--timeout-seconds`，需要凭据时使用 `--api-key-env`。
可选 `--enable-thinking false` 会固定该模板参数；默认省略，不自动改变模板。
串行执行、每条一次；不自动重试错误或重评到通过。

`evaluations.jsonl` 保留样例身份、期望/实际状态、固定原因码与耗时，`summary.json` 分别列出
规则、mock 和真实模型的误报、漏报、错误、无法判定及适用覆盖。输出不保存回答正文或原始异常。
mock 命中人工标签只证明 HTTP 协议闭环；串行小语料结果不证明真实语义可靠性或目标 RPS 容量。
