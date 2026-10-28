# SGLang 七工具真实服务验证结果

同一台 Windows Docker GPU 服务、同一个 Qwen3.5-4B 模型，共执行预先固定的56组比较。55组取得完整原生报告；47组通过请求与指标完整性检查，8组 SGLang 原生 bench 因输入 token 统计口径差异标为 indeterminate，1组 AISBench 停滞后取消。perf-benchmark 的8组均为16请求全部成功、0失败、0取消，648项独立事实与公式检查通过。各 Trial 和两次重复分别保留，没有合并统计窗口。

主要比较对象为 GuideLLM、AISBench、EvalScope，同时保留 vLLM bench、AIPerf、SGLang bench 的结果。表中显示原生平均值；工具链接指向该组原生结果，取消组指向其日志。后续离线审查确认本次比较 adapter 遗漏了 GuideLLM 的隐式 ignore_eos=true：8组虽有完整原生结果，输出策略均与原计划的自然 EOS 不等价。它们作为原始缺陷证据保留，不能充当公平性能对照；完整性检查与可比性分开记录。

## 固定条件

- 每组16个单轮流式 chat 请求，并发1或4，各2次；第二次按相反工具顺序执行。计划896个计入各工具测量的请求，不能把计划数当作实际完整请求数。vLLM bench 的 readiness probe 另计。
- 随机场景由本工具生成，目标为本地文件与关闭 thinking 模板下每请求512输入 token；服务实测 usage 每组为8529输入 token。GSM8K 使用官方 test 数据前16题原文，每组服务输入1212 token。
- temperature=0，chat_template_kwargs.enable_thinking=false，最大输出128 token。原计划保留自然 EOS；实际 GuideLLM 隐式开启 ignore_eos=true。完整组本次实际总输出均为2048 token；该数字来自报告，不由最大输出参数补算，也不证明各工具 EOS 策略相同。
- SGLang 使用 --disable-radix-cache，客户端正式比较关闭 observation；DCGM保持同一运行状态。模型与准确 tokenizer 文件、输入哈希见 [输入 manifest](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/inputs-thinking-off/manifest.json)。

## 原生统计窗口

同名字段不保证相同边界。perf-benchmark 使用 ResultReader 的 Trial overall 正式窗口；TTFT 按输出事件，TPOT 使用首末输出事件跨度。GuideLLM 的 TPOT 为其 token 加权统计，输出吞吐来自内部 token timeline，不能解释为其他工具的总输出 token 除整体窗口。vLLM、SGLang 的原生事件与结束点、AIPerf/EvalScope/AISBench 的原生分母均保留；完整定义及窗口在每组 normalized.json 和原生报告中。这里不据这些异构统计做工具性能排名。

表中“原生请求率”和“原生输出率”是各工具原生报告字段，不统一成相同窗口。GuideLLM 在请求率中显式传入测量起止点，输出率则从首个到末个输出事件建立时长加权的局部速率分布，没有传入整体测量窗口；其后续迭代事件时间由首末时间等距重建。见实际使用的 [compile 源码](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/benchmark/schemas/metrics.py:932)、[速率分布计算](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/schemas/base/statistics.py:313) 与 [输出事件构造](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/schemas/base/request_stats.py:403)。

以随机C1第1次 GuideLLM 为例，原生请求率0.513909req/s对应16请求/31.133900秒；原生输出率66.692269tok/s对应2048 token/30.708207秒的输出事件跨度。两个窗口相差首 token 前0.425146秒和结束尾段0.000547秒，所以原生输出率不等于原生请求率×128。逐请求 output_tokens/request_latency 的算术平均另为65.920158tok/s，也不是表中字段。这里的重算仅用于解释来源，保留正式原值；8组核查与源码文件SHA256见 [GuideLLM原生窗口核查](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/guidellm-native-window-audit.json)。

## 随机输入 并发1

单位：TTFT、TPOT为ms，E2E为s，请求吞吐为req/s，输出吞吐为tok/s。输入和输出为该组16请求的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-ours/results.sqlite) | 1 | 16 / 0 | 8529 / 2048 | 101.808 | 1.939 | 14.466 | 0.515 | 65.918 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-guidellm/benchmarks.json) | 1 | 16 / 0 | 8529 / 2048 | 110.939 | 1.945 | 14.435 | 0.514 | 66.692 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-aisbench/native_cli.log) | 1 | — | — | — | — | — | — | — | 取消 无终报 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-evalscope/native_result.json) | 1 | 16 / 0 | 8529 / 2048 | 99.700 | 2.059 | 15.430 | 0.486 | 62.168 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-vllm/result.json) | 1 | 16 / 0 | 8529 / 2048 | 89.837 | 2.073 | 15.615 | 0.482 | 61.740 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 8529 / 2048 | 107.680 | 2.069 | 15.447 | 0.483 | 61.797 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c1-sglang/native-result.jsonl) | 1 | 16 / 0 | 8160 / 2048 | 108.354 | 2.074 | 15.479 | 0.481 | 61.580 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-ours/results.sqlite) | 2 | 16 / 0 | 8529 / 2048 | 106.159 | 2.067 | 15.437 | 0.483 | 61.845 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-guidellm/benchmarks.json) | 2 | 16 / 0 | 8529 / 2048 | 112.493 | 2.082 | 15.502 | 0.480 | 62.178 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-aisbench/native/20261028_014343/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 8529 / 2048 | 103.700 | 2.072 | 15.500 | 0.482 | 61.757 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-evalscope/native_result.json) | 2 | 16 / 0 | 8529 / 2048 | 98.280 | 2.060 | 15.450 | 0.485 | 62.130 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-vllm/result.json) | 2 | 16 / 0 | 8529 / 2048 | 88.302 | 2.049 | 15.438 | 0.488 | 62.465 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 8529 / 2048 | 101.409 | 2.070 | 15.500 | 0.483 | 61.788 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c1-sglang/native-result.jsonl) | 2 | 16 / 0 | 8160 / 2048 | 106.558 | 2.074 | 15.488 | 0.482 | 61.634 | 输入差异 |

## 随机输入 并发4

单位：TTFT、TPOT为ms，E2E为s，请求吞吐为req/s，输出吞吐为tok/s。输入和输出为该组16请求的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-ours/results.sqlite) | 1 | 16 / 0 | 8529 / 2048 | 289.067 | 2.442 | 16.951 | 1.634 | 209.181 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-guidellm/benchmarks.json) | 1 | 16 / 0 | 8529 / 2048 | 291.168 | 2.444 | 16.937 | 1.626 | 215.879 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-aisbench/native/20261028_013022/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 8529 / 2048 | 296.200 | 2.439 | 16.900 | 1.638 | 209.669 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-evalscope/native_result.json) | 1 | 16 / 0 | 8529 / 2048 | 306.940 | 2.452 | 16.890 | 1.631 | 208.727 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-vllm/result.json) | 1 | 16 / 0 | 8529 / 2048 | 234.608 | 2.381 | 16.903 | 1.679 | 214.975 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 8529 / 2048 | 299.575 | 2.453 | 16.959 | 1.626 | 208.109 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-random-c4-sglang/native-result.jsonl) | 1 | 16 / 0 | 8160 / 2048 | 296.778 | 2.451 | 16.960 | 1.624 | 207.871 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-ours/results.sqlite) | 2 | 16 / 0 | 8529 / 2048 | 314.054 | 2.469 | 16.968 | 1.615 | 206.727 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-guidellm/benchmarks.json) | 2 | 16 / 0 | 8529 / 2048 | 300.184 | 2.456 | 16.965 | 1.620 | 215.735 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-aisbench/native/20261028_014719/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 8529 / 2048 | 289.200 | 2.444 | 17.000 | 1.635 | 209.258 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-evalscope/native_result.json) | 2 | 16 / 0 | 8529 / 2048 | 305.920 | 2.456 | 16.930 | 1.628 | 208.393 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-vllm/result.json) | 2 | 16 / 0 | 8529 / 2048 | 235.572 | 2.382 | 16.898 | 1.679 | 214.904 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 8529 / 2048 | 278.270 | 2.424 | 16.899 | 1.648 | 210.929 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-random-c4-sglang/native-result.jsonl) | 2 | 16 / 0 | 8160 / 2048 | 308.098 | 2.454 | 16.900 | 1.622 | 207.602 | 输入差异 |

## GSM8K 原始问题 并发1

单位：TTFT、TPOT为ms，E2E为s，请求吞吐为req/s，输出吞吐为tok/s。输入和输出为该组16请求的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-ours/results.sqlite) | 1 | 16 / 0 | 1212 / 2048 | 60.280 | 2.023 | 15.456 | 0.494 | 63.198 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-guidellm/benchmarks.json) | 1 | 16 / 0 | 1212 / 2048 | 71.828 | 2.030 | 15.410 | 0.492 | 63.920 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-aisbench/native/20261028_013410/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 1212 / 2048 | 51.800 | 2.007 | 15.400 | 0.498 | 63.769 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-evalscope/native_result.json) | 1 | 16 / 0 | 1212 / 2048 | 60.840 | 2.025 | 15.470 | 0.494 | 63.200 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-vllm/result.json) | 1 | 16 / 0 | 1212 / 2048 | 41.388 | 2.004 | 15.452 | 0.499 | 63.871 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 1212 / 2048 | 58.157 | 2.014 | 15.400 | 0.496 | 63.506 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-sglang/native-result.jsonl) | 1 | 16 / 0 | 1180 / 2048 | 62.536 | 2.018 | 15.397 | 0.495 | 63.335 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-ours/results.sqlite) | 2 | 16 / 0 | 1212 / 2048 | 61.322 | 2.022 | 15.437 | 0.494 | 63.244 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-guidellm/benchmarks.json) | 2 | 16 / 0 | 1212 / 2048 | 66.973 | 2.022 | 15.392 | 0.494 | 64.063 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-aisbench/native/20261028_015110/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 1212 / 2048 | 63.000 | 2.019 | 15.400 | 0.495 | 63.393 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-evalscope/native_result.json) | 2 | 16 / 0 | 1212 / 2048 | 56.430 | 2.013 | 15.410 | 0.497 | 63.583 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-vllm/result.json) | 2 | 16 / 0 | 1212 / 2048 | 41.037 | 2.000 | 15.423 | 0.500 | 64.002 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 1212 / 2048 | 57.485 | 2.012 | 15.391 | 0.497 | 63.578 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c1-sglang/native-result.jsonl) | 2 | 16 / 0 | 1180 / 2048 | 61.651 | 2.027 | 15.476 | 0.492 | 63.025 | 输入差异 |

## GSM8K 原始问题 并发4

单位：TTFT、TPOT为ms，E2E为s，请求吞吐为req/s，输出吞吐为tok/s。输入和输出为该组16请求的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-ours/results.sqlite) | 1 | 16 / 0 | 1212 / 2048 | 156.392 | 2.258 | 16.547 | 1.766 | 226.060 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-guidellm/benchmarks.json) | 1 | 16 / 0 | 1212 / 2048 | 139.713 | 2.234 | 16.477 | 1.775 | 236.167 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-aisbench/native/20261028_013925/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 1212 / 2048 | 137.700 | 2.228 | 16.500 | 1.793 | 229.502 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-evalscope/native_result.json) | 1 | 16 / 0 | 1212 / 2048 | 139.180 | 2.239 | 16.530 | 1.786 | 228.560 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-vllm/result.json) | 1 | 16 / 0 | 1212 / 2048 | 72.765 | 2.162 | 16.454 | 1.849 | 236.692 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 1212 / 2048 | 161.048 | 2.250 | 16.448 | 1.776 | 227.267 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c4-sglang/native-result.jsonl) | 1 | 16 / 0 | 1180 / 2048 | 127.026 | 2.223 | 16.502 | 1.790 | 229.114 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-ours/results.sqlite) | 2 | 16 / 0 | 1212 / 2048 | 133.150 | 2.227 | 16.488 | 1.792 | 229.390 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-guidellm/benchmarks.json) | 2 | 16 / 0 | 1212 / 2048 | 137.539 | 2.232 | 16.484 | 1.778 | 236.485 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-aisbench/native/20261028_015458/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 1212 / 2048 | 133.200 | 2.224 | 16.500 | 1.797 | 230.003 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-evalscope/native_result.json) | 2 | 16 / 0 | 1212 / 2048 | 118.980 | 2.214 | 16.500 | 1.805 | 231.023 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-vllm/result.json) | 2 | 16 / 0 | 1212 / 2048 | 70.194 | 2.179 | 16.603 | 1.834 | 234.744 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 1212 / 2048 | 146.400 | 2.247 | 16.538 | 1.778 | 227.637 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r02-gsm8k-c4-sglang/native-result.jsonl) | 2 | 16 / 0 | 1180 / 2048 | 164.176 | 2.269 | 16.575 | 1.741 | 222.907 | 输入差异 |

## 需要保留的差异

GuideLLM 原始报告保存的 request_args.body 明确含 ignore_eos=true、max_completion_tokens=128；这是其 formatter 把数据集 output_tokens_count 转为定长输出策略的结果。本次 adapter 只传最大输出数，未覆盖这一默认，是比较配置缺陷。32条离线原生 formatter 调用证明，现有 extras.body 加 ignore_eos=false 会在生成默认参数后覆盖它，唯一变化就是该字段；原始56组没有中途改动或重试。见 [每组实际请求参数与独立可比性状态](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/comparability-audit.json) 和 [原生构造器单变量证明](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/guidellm-native-policy-builder.json)。修正后的双方对照将单独保存，不能覆盖这些原组。

SGLang bench 的原生输入总数为随机8160、GSM8K1180；其每请求输出对象读取到的服务 usage 则是8529、1212。前者用 loader 默认 thinking 模板估算，后者来自真实服务。正式原值没有被 usage 或本地估算替换，因此8组整体标为 indeterminate，原生 TTFT、E2E、TPOT与输出吞吐仍照常展示。

随机输入的本地8192与服务8529另有独立原因：相同文件与渲染文本下，服务的 Transformers 5.12.1 Qwen2Tokenizer 重建了不含组合标记字符类的 Split 正则。隔离环境逐条重现了服务 token ID；只恢复文件正则即回到8192，单独改 trim_offsets 不改变8529。这个精确复现没有证明本工具生成器违反文件计数契约，也没有修改生产依赖或原始结果。见 [分词规则因果诊断](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/tokenizer-rule-diagnosis.json)；上游对应的[5.12.1源码](https://github.com/huggingface/transformers/blob/v5.12.1/src/transformers/models/qwen2/tokenization_qwen2.py#L75)与[映射修复PR](https://github.com/huggingface/transformers/pull/49116)。

首次随机C1 AISBench只有11条成功 partial detail，进度为POST12/RECV11，没有原生最终报告。客户端在服务 decode 完成后仍等待TCP，659.75秒后按授权取消独立进程组；不据这些诊断补写最终提交、失败数或延迟。其余7组 AISBench 均正常完成。--debug 下 monitor 退出是预期行为，不能当作该停滞的根因。见 [操作记录](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/operator-interventions.json) 与 [后续有界停止规则](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/ais-operational-stall-policy.json)。

## 本工具的事实与公式核验

8组各81项独立检查全部通过：原始整数ns到每请求TTFT/E2E/TPOT、均值、样本标准差、离散分位，以及正式 overall 窗口、token总数和吞吐。ITL只独立验证事件间隔数量与望远镜均值；单个间隔未持久化，未把其分位或标准差补造为已验证。完整成功组没有非零失败或取消人口，不能据此验收它们的非零分母语义。

这些原始组仍属于 standard-window-v12，后续产品修复的 v13没有回写到这些报告。真实失败事实另行暴露的空成功人口平均 token=0问题，已用8个 typed事实场景修正并单独验证；不能拿本次全部成功场景作为该修复的真实失败验收。

## 可追溯文件

- [每组原始矩阵和正式来源路径及SHA256](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/report.json)
- [56组独立行和648项核验汇总](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/independent-audit.json)
- [工具版本 源码身份和dirty diff hash](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/source-identities.json)
- [正式文本跨六个本地环境的token ID核查](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/local-tokenizer-version-check.json)
- [空成功平均token修复的独立红绿证据](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/metrics-empty-mean-fix-validation.json)

两次重复、每组16请求适合验证功能与口径，不能证明GPU饱和能力或稳定尾延迟。
