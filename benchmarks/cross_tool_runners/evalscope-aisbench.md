# EvalScope / AISBench 的实际工具运行适配

`evalscope_aisbench.py` 只准备同一份固定负载、传入原生参数并保存原生输出，不重写请求解析、计时或指标公式。Mock 服务由外层启动，所有工具须顺序运行，避免客户端相互争抢 CPU。

| 工具 | 本地源码 | 本轮源码 HEAD | 实际入口 |
| --- | --- | --- | --- |
| [EvalScope](https://github.com/modelscope/evalscope) | `/Users/zcw/Desktop/workspace/evalscope` | `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95` | `evalscope.perf.main.run_perf_benchmark(config)` |
| [AISBench](https://github.com/AISBench/benchmark) | `/Users/zcw/Desktop/workspace/benchmark` | `0317fdeec7d0fe186657e9d843cb4a6a860731ca` | `python -m ais_bench.benchmark.cli.main config.py -m perf` |

每个请求使用一个 user message，正文为 `"A " * 32`，请求 `max_tokens=8`。并发只取 1 或 4，固定请求数 40，无 warmup、重试、随机正文和模型下载。服务端返回的 usage 是 token 对照事实；本地 tokenizer 只满足工具的离线准备与原生统计需要。流式请求开启 `stream_options.include_usage`。具体输出事件数量由统一 mock profile 决定，不从 SSE 事件数推算 token。

AISBench 当前原生代码以 `for _ in range(self.retry)` 控制总尝试次数，故本轮使用 `retry=1` 表示仅尝试一次；`retry=0` 会完全不发请求。EvalScope 的连接检查包含重试循环，本轮设置 `no_test_connection=True`；正式请求的 `AioHttpClient.post` 只执行一次。

## 环境与执行

使用独立 Python 3.12 环境：

```bash
uv venv --python 3.12 /tmp/perf-benchmark-cross-tools-2026-10-13/evalscope-env
uv venv --python 3.12 /tmp/perf-benchmark-cross-tools-2026-10-13/aisbench-env
uv pip install --python /tmp/perf-benchmark-cross-tools-2026-10-13/evalscope-env/bin/python \
  -r benchmarks/cross_tool_runners/requirements-evalscope.txt
uv pip install --python /tmp/perf-benchmark-cross-tools-2026-10-13/aisbench-env/bin/python \
  -r benchmarks/cross_tool_runners/requirements-aisbench.txt
uv pip install --python /tmp/perf-benchmark-cross-tools-2026-10-13/aisbench-env/bin/python \
  --no-deps -e /Users/zcw/Desktop/workspace/benchmark
```

依赖环境与工具仓库分离。AISBench 的运行时约束包含 `numpy<2`，因此须使用与 NumPy 1.26 兼容的 PyArrow 20.0.0；本轮使用 Transformers 4.57.1。依赖快照由实际环境导出，复跑优先使用快照，不依赖最新版本。

调用示例（`PORT`、`RUN_ID`、`TOKENIZER`、`OUTPUT` 由外层试验指定）：

```bash
/tmp/perf-benchmark-cross-tools-2026-10-13/evalscope-env/bin/python \
  benchmarks/cross_tool_runners/evalscope_aisbench.py \
  --tool evalscope --root /Users/zcw/Desktop/workspace/evalscope \
  --base-url "http://127.0.0.1:PORT/runs/RUN_ID/v1" \
  --tokenizer TOKENIZER --output OUTPUT --count 40 --concurrency 1 --stream

/tmp/perf-benchmark-cross-tools-2026-10-13/aisbench-env/bin/python \
  benchmarks/cross_tool_runners/evalscope_aisbench.py \
  --tool aisbench --root /Users/zcw/Desktop/workspace/benchmark \
  --base-url "http://127.0.0.1:PORT/runs/RUN_ID/v1" \
  --tokenizer TOKENIZER --output OUTPUT --count 40 --concurrency 1 --stream
```

将 `--stream` 改为 `--no-stream` 执行非流式配置。AISBench 的原生 API 会附加 `v1/chat/completions`，适配器因此传入 `.../runs/RUN_ID/` 服务根路径，确保最终出站地址与其他工具相同。

## 本地源码状态与导入范围

EvalScope 的根 `__init__.py` 会注册大量精度评估器，而本轮只使用其独立 serving benchmark。给定 checkout 还存在此前已经删除的 `evalscope/perf/plugin/datasets/trie.py`，其全量 dataset 注册入口仍然引用这个文件。适配器保留该本地状态，通过临时 namespace 指向原 checkout，显式注册原生 OpenAI API 和 `line_by_line` dataset，随后调用原生 `run_perf_benchmark`。所有实际 HTTP、调度、时间记录、SQLite、统计与报告代码均来自该 checkout；此导入范围须作为实验环境说明保留，不将结果描述为未经调整的完整 EvalScope CLI 测试。

AISBench 使用原生 CLI 和原生配置类型，关闭 warmup，使用 `--debug` 在单任务进程中执行。本机 macOS 有两个在发出请求前发生的平台问题：默认 `spawn` 无法 pickle `LocalRunner.launch` 内定义的监控函数；`SharedMemory(create=True, size=24)` 实际返回 16,384 字节页，原生 progress IPC 初始化对整块 buffer 赋值 24 字节报错。Harness 在创建线程前选择 `fork`，并仅将私有 progress IPC 初始化的 `shm.buf[:] = ...` 改为 `shm.buf[:MESSAGE_SIZE] = ...`。FMT、MESSAGE_SIZE、IPC 读取方、原生 HTTP、解析器、请求时间戳和指标公式保持原有实现。

这些适配只在独立试验进程中生效，不编辑 AISBench 源文件。原生 `--debug` 仍会启动独立 Python task 进程，因此适配通过仅加入 AISBench 子进程 `PYTHONPATH` 的 `aisbench_platform/sitecustomize.py` 和显式环境标志传播。其他工具的进程不设置这个标志或路径。`platform-provenance.json` 保存原函数源码、SHA256、替换 helper 源码、平台及理由；首次失败的命令和日志也单独保留。此结果应描述为带上述 macOS 运行适配的实际 AISBench 性能路径。配置、命令及 stdout/stderr 均保留，以识别 CLI 返回码之外的任务失败。

## 证据文件

- EvalScope：`config.json`、`requests.jsonl`、`native_result.json` 和 `native/` 下的 `benchmark_data.db`、原生 summary、percentiles、报告。
- AISBench：`config.py`、`dataset.jsonl`、`command.json`、`native_cli.log`、`platform-provenance.json` 以及 `native/` 下的原生请求明细、性能 CSV、报告。
- 共同的 `adapter_result.json` 保存配置身份和原生 artifact 路径，不另算一套指标。
- `normalized.json` 仅映射原生报告字段和换算显示单位；原生非有限统计值转换为 `null` 并标注 `unavailable_native_values`，保留原始文件中的数值。EvalScope `native_request_facts.json` 从原生 SQLite 摘出请求时间与 token 字段。需要单独提取时使用 `--tool evalscope|aisbench --output OUTPUT --extract-only`，不访问服务或重跑负载。

必须对照服务端记录核验实际出站请求数、stream 标志、提示正文、usage、发送时间及测量窗口。原生报告的相同字段名不构成相同定义；尤其非流式 TTFT、TPOT、ITL 和 stream 尾部 control/usage 延迟须按各工具源码解释。

## RS-3：一次停滞的等待点

2026-10-29。这节只给等待点贴标签，不改 `--timeout` 的默认值，也不重跑 2026-10-28 的矩阵。

`run_aisbench` 把原生进程包在 `subprocess.run(..., timeout=args.timeout)` 里，默认 240 秒。七工具矩阵把 `compare.py` 的 `--timeout`（默认 1800 秒）传进来，外层再用 `process.wait(timeout=args.timeout + 60)` 等待独立进程组。这些是 harness 的等待上限。

已发表的 SGLang 随机 C1 R1 不是这颗默认计时器的记录：11 条原生成功、POST 12、RECV 11、659.75 秒后按授权取消进程组、没有最终报告。659.75 小于默认的 1860 秒等待，也不是 240 秒。请求级 timeout 在当时的计划里没有出现。`--debug` 下 monitor 退出是预期行为，不是这次停滞的原因。客户端在服务 decode 之后仍等待 TCP 是已记录的现象；本仓库没有线程或套接字现场，所以等待点保持未定位。

标签入口是 `benchmarks/aisbench_stall_wait_point.py`。它不发请求。服务不在 `:30000` 时记离线 Soft-OK。新的 run id 若正常写出最终报告，记 not-reproduced，卡片不因此失败。后续完成的组只作对照。一次案例不能写成 AISBench 与 SGLang 普遍不兼容。缺终报时不把 11 条补成 16，不补失败数，不补延迟。

## W3-5：Formal 重测只加记录钩子

2026-11-03。这节不改 `--timeout` 的默认 240 秒，也不从适配器启动 Windows Docker。RS-3 那一节仍是 Soft-OK 历史。它不是这张 Formal 卡的证明。

父进程设置 `PERF_BENCHMARK_AISBENCH_FORMAL=1` 时，`adapter_result.json` 增加 `formal_wait_point`。戳固定为 card `W3-5`、clear `aisbench_stall_waitpoint_live`。`proves_cause`、`formal_done`、`launches_benchmark`、`changes_timeout_default` 和 `live_result` 都是 false。环境里如果写成别的 card，戳仍改回 W3-5。未设置这个变量时，适配器结果与以前相同。

判定在同一个标签器的 `--formal`。没有捕获时 `outcome` 是 `live_contrast_not_executed`，没有新的 run id。CLEAR≠RS-3 Soft-OK reuse，CLEAR≠普遍不兼容，CLEAR≠invent-root-cause，CLEAR≠rewrite-history。镜像先用 `docker.xuanyuan.run/lmsysorg/sglang:latest`，Eng 限定范围时才用 `docker.xuanyuan.run/vllm/vllm-openai:latest`。主机是 Windows Docker xuanyuan。说明见 `docs/research/aisbench-stall-waitpoint-live-2026-11-03.md`。
