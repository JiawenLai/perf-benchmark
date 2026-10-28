# vLLM 七工具真实服务验证结果

原固定56组全部结束，56个原生进程完成：46组通过请求与指标完整性检查，8组 SGLang bench 输入统计不一致，2组 GuideLLM 的 GSM8K/C1 原生最终结果只有15/16请求。另有独立的可比性缺陷：GuideLLM 全部8组实际发送 ignore_eos=true，与计划的自然 EOS 不等价；这些原组保留，不能当作公平输出策略对照。

perf-benchmark 的8组均为16请求全部成功、0失败、0取消，648项独立事实与公式检查通过。所有原生 Trial 与重复分别展示，不合并窗口、不补造缺失请求或 token。

## 固定条件

- Qwen3.5-4B，Windows Docker 的 RTX4070TiSUPER16GiB；vLLM容器1ee21e7fa6b3，启用已单独验证的 VLLM_WSL2_ENABLE_PIN_MEMORY=1，--no-enable-prefix-caching。正式比较关闭 observation，DCGM状态保持，无并行压测。
- 每组16条原始输入，随机与官方 GSM8K test 前16题；C1/C4各2次，第二次工具反序。原计划896个计量请求，计划不能替代实际完整性结果。
- temperature=0、chat_template_kwargs.enable_thinking=false、最大输出128。GuideLLM原组隐式ignore_eos=true；其他工具按各自冻结配置执行，实际结束方式与输出以原生事实为准。输出实际可短于128，不从上限补算。
- 服务实测每个完整随机组输入8529 token，完整GSM8K组1212；SGLang bench另有原生估算口径，见下文。
- 驱动、原adapter与生产执行源在矩阵期间冻结，开跑/结束身份一致；后续EOS修正发生在原矩阵final_identity写入和原源码后审保存之后。

## 原生字段与窗口

表中两个速率分别是各工具的原生请求率与原生输出率，不把不同窗口强行改成一种定义。TTFT、E2E、TPOT保留各工具原生主统计；GuideLLM TPOT为token加权均值，其输出率使用内部输出事件时间轴，且后续迭代时间由首末点等距重建；perf-benchmark使用正式Trial overall窗口与输出事件事实。GuideLLM输出率不等于原生请求率×每请求输出数，也不是逐请求输出率的算术平均。具体源码和数值例证见 [SGLang报告的原生窗口说明](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md)。本报告不据异构字段进行绝对工具或引擎排名。

## 随机输入 并发1

单位：TTFT、TPOT为ms，E2E为s，原生请求率为req/s，原生输出率为tok/s。输入、输出为该独立组的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-ours/results.sqlite) | 1 | 16 / 0 | 8529 / 2048 | 110.952 | 2.106 | 15.709 | 0.474 | 60.702 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-guidellm/benchmarks.json) | 1 | 16 / 0 | 8529 / 2048 | 116.212 | 2.110 | 15.699 | 0.474 | 61.321 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-aisbench/native/20261028_031517/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 8529 / 2048 | 106.800 | 2.100 | 15.700 | 0.476 | 60.935 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-evalscope/native_result.json) | 1 | 16 / 0 | 8529 / 2048 | 108.620 | 2.100 | 15.680 | 0.476 | 60.939 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-vllm/result.json) | 1 | 16 / 0 | 8529 / 2048 | 106.295 | 2.091 | 15.629 | 0.478 | 61.204 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 8529 / 2048 | 115.211 | 2.108 | 15.691 | 0.474 | 60.686 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-sglang/native-result.jsonl) | 1 | 16 / 0 | 8160 / 2048 | 120.339 | 2.104 | 15.622 | 0.475 | 60.766 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-ours/results.sqlite) | 2 | 16 / 0 | 8529 / 2048 | 105.925 | 2.085 | 15.583 | 0.479 | 61.301 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-guidellm/benchmarks.json) | 2 | 16 / 0 | 8529 / 2048 | 125.141 | 2.110 | 15.624 | 0.474 | 61.549 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-aisbench/native/20261028_033039/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 8529 / 2048 | 111.600 | 2.092 | 15.600 | 0.478 | 61.183 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-evalscope/native_result.json) | 2 | 16 / 0 | 8529 / 2048 | 102.330 | 2.097 | 15.700 | 0.477 | 61.043 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-vllm/result.json) | 2 | 16 / 0 | 8529 / 2048 | 90.799 | 2.086 | 15.710 | 0.479 | 61.357 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 8529 / 2048 | 100.120 | 2.094 | 15.697 | 0.477 | 61.105 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c1-sglang/native-result.jsonl) | 2 | 16 / 0 | 8160 / 2048 | 106.907 | 2.084 | 15.571 | 0.479 | 61.354 | 输入差异 |

## 随机输入 并发4

单位：TTFT、TPOT为ms，E2E为s，原生请求率为req/s，原生输出率为tok/s。输入、输出为该独立组的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-ours/results.sqlite) | 1 | 16 / 0 | 8529 / 2024 | 259.183 | 2.457 | 17.494 | 1.607 | 203.308 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-guidellm/benchmarks.json) | 1 | 16 / 0 | 8529 / 2048 | 309.540 | 2.514 | 17.351 | 1.584 | 212.169 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-aisbench/native/20261028_031931/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 8529 / 2024 | 262.900 | 2.458 | 17.500 | 1.608 | 203.464 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-evalscope/native_result.json) | 1 | 16 / 0 | 8529 / 2024 | 301.630 | 2.498 | 17.490 | 1.585 | 200.445 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-vllm/result.json) | 1 | 16 / 0 | 8529 / 2024 | 209.373 | 2.412 | 17.543 | 1.639 | 207.326 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 8529 / 2024 | 268.086 | 2.463 | 17.481 | 1.605 | 203.016 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c4-sglang/native-result.jsonl) | 1 | 16 / 0 | 8160 / 2024 | 263.688 | 2.457 | 17.470 | 1.606 | 203.178 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-ours/results.sqlite) | 2 | 16 / 0 | 8529 / 2024 | 266.584 | 2.449 | 17.375 | 1.613 | 204.048 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-guidellm/benchmarks.json) | 2 | 16 / 0 | 8529 / 2048 | 319.451 | 2.511 | 17.246 | 1.585 | 213.699 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-aisbench/native/20261028_033403/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 8529 / 2024 | 289.600 | 2.474 | 17.400 | 1.599 | 202.243 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-evalscope/native_result.json) | 2 | 16 / 0 | 8529 / 2024 | 270.180 | 2.451 | 17.370 | 1.615 | 204.314 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-vllm/result.json) | 2 | 16 / 0 | 8529 / 2024 | 208.920 | 2.389 | 17.366 | 1.656 | 209.478 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 8529 / 2024 | 256.097 | 2.436 | 17.365 | 1.623 | 205.279 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-random-c4-sglang/native-result.jsonl) | 2 | 16 / 0 | 8160 / 2024 | 264.367 | 2.443 | 17.352 | 1.615 | 204.334 | 输入差异 |

## GSM8K 并发1

单位：TTFT、TPOT为ms，E2E为s，原生请求率为req/s，原生输出率为tok/s。输入、输出为该独立组的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-ours/results.sqlite) | 1 | 16 / 0 | 1212 / 2048 | 66.452 | 2.049 | 15.614 | 0.487 | 62.367 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-guidellm/benchmarks.json) | 1 | 15 / 0 | 1106 / 1920 | 76.549 | 2.052 | 15.549 | 0.487 | 62.876 | 请求不足 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-aisbench/native/20261028_032230/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 1212 / 2048 | 73.600 | 2.054 | 15.600 | 0.487 | 62.288 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-evalscope/native_result.json) | 1 | 16 / 0 | 1212 / 2048 | 66.340 | 2.040 | 15.540 | 0.490 | 62.726 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-vllm/result.json) | 1 | 16 / 0 | 1212 / 2048 | 52.590 | 2.027 | 15.543 | 0.493 | 63.152 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 1212 / 2048 | 69.903 | 2.042 | 15.528 | 0.489 | 62.649 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-sglang/native-result.jsonl) | 1 | 16 / 0 | 1180 / 2048 | 66.486 | 2.042 | 15.556 | 0.489 | 62.631 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-ours/results.sqlite) | 2 | 16 / 0 | 1212 / 2048 | 88.447 | 2.084 | 15.710 | 0.479 | 61.345 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-guidellm/benchmarks.json) | 2 | 15 / 0 | 1106 / 1920 | 84.248 | 2.058 | 15.534 | 0.486 | 63.038 | 请求不足 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-aisbench/native/20261028_033747/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 1212 / 2048 | 73.300 | 2.045 | 15.500 | 0.489 | 62.592 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-evalscope/native_result.json) | 2 | 16 / 0 | 1212 / 2048 | 76.120 | 2.049 | 15.530 | 0.488 | 62.468 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-vllm/result.json) | 2 | 16 / 0 | 1212 / 2048 | 58.763 | 2.085 | 15.951 | 0.480 | 61.399 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 1212 / 2048 | 70.701 | 2.044 | 15.539 | 0.489 | 62.579 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c1-sglang/native-result.jsonl) | 2 | 16 / 0 | 1180 / 2048 | 68.880 | 2.045 | 15.563 | 0.488 | 62.518 | 输入差异 |

## GSM8K 并发4

单位：TTFT、TPOT为ms，E2E为s，原生请求率为req/s，原生输出率为tok/s。输入、输出为该独立组的原生总数。

| 工具 | 重复 | 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-ours/results.sqlite) | 1 | 16 / 0 | 1212 / 2048 | 152.785 | 2.280 | 16.753 | 1.750 | 224.049 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-guidellm/benchmarks.json) | 1 | 16 / 0 | 1212 / 2048 | 176.697 | 2.323 | 16.895 | 1.713 | 229.901 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-aisbench/native/20261028_032636/performances/mock-chat/fixed-prompt.json) | 1 | 16 / 0 | 1212 / 2048 | 145.200 | 2.277 | 16.800 | 1.754 | 224.573 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-evalscope/native_result.json) | 1 | 16 / 0 | 1212 / 2048 | 149.220 | 2.284 | 16.810 | 1.750 | 223.983 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-vllm/result.json) | 1 | 16 / 0 | 1212 / 2048 | 91.355 | 2.223 | 16.781 | 1.799 | 230.243 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-aiperf/artifacts/profile_export_aiperf.json) | 1 | 16 / 0 | 1212 / 2048 | 127.219 | 2.261 | 16.800 | 1.767 | 226.138 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c4-sglang/native-result.jsonl) | 1 | 16 / 0 | 1180 / 2048 | 165.490 | 2.304 | 16.838 | 1.730 | 221.476 | 输入差异 |
| [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-ours/results.sqlite) | 2 | 16 / 0 | 1212 / 2048 | 128.637 | 2.262 | 16.795 | 1.765 | 225.882 | 通过 |
| [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-guidellm/benchmarks.json) | 2 | 16 / 0 | 1212 / 2048 | 157.892 | 2.292 | 16.797 | 1.735 | 231.468 | 输出策略不同 |
| [AISBench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-aisbench/native/20261028_034100/performances/mock-chat/fixed-prompt.json) | 2 | 16 / 0 | 1212 / 2048 | 156.900 | 2.289 | 16.800 | 1.745 | 223.324 | 通过 |
| [EvalScope](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-evalscope/native_result.json) | 2 | 16 / 0 | 1212 / 2048 | 130.330 | 2.269 | 16.840 | 1.762 | 225.493 | 通过 |
| [vLLM bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-vllm/result.json) | 2 | 16 / 0 | 1212 / 2048 | 90.727 | 2.219 | 16.755 | 1.802 | 230.616 | 通过 |
| [AIPerf](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-aiperf/artifacts/profile_export_aiperf.json) | 2 | 16 / 0 | 1212 / 2048 | 143.081 | 2.277 | 16.801 | 1.756 | 224.757 | 通过 |
| [SGLang bench](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r02-gsm8k-c4-sglang/native-result.jsonl) | 2 | 16 / 0 | 1180 / 2048 | 147.495 | 2.280 | 16.788 | 1.749 | 223.834 | 输入差异 |

## 暴露的缺陷与限制

本次比较adapter把GuideLLM数据集 output_tokens_count=128 当作最大长度，但其原生formatter会据此生成ignore_eos=true。原报告保存的request_args逐条证实该字段，正文也逐条对应原正式输入；这是我们的比较配置缺陷。最小修正通过原生extras.body.ignore_eos=false覆盖，实际prepare_guidellm生成配置与32条离线原生formatter调用已验证唯一变化就是该字段；原组不重写。双方同场景、同请求、固定AB/BA两次的补充将独立留档，见 [预先固定的补充计划](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/natural_eos_supplement_plan.json)。GuideLLM自身continuous_usage_stats=true与原生计时定义保留，EOS修正不改变它们。

GuideLLM的GSM8K/C1两次原生正式均只有15提交/成功、0报告失败/未完成，输入1106、输出1920；进程exit0没有让该组通过完整性检查。原生scheduler_state同时显示created16、processed15、processing1，其进度浅快照又显示remaining_requests0。源码存在shutdown_event先于末次更新入队、消费循环timeout后退出的具体竞态风险，但当前没有完整线程轨迹证明最终原因。服务日志里的16个HTTP200是流开始，不等于16条完整响应；两端时钟还有约5.53秒单次读数差，不能裸对UTC。详见 [独立收尾审查](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/guidellm_final_update_review.md)。这些事实不能补成16，也不证明是本工具指标缺陷。

随机C4首轮本工具有一请求实测104输出token、finish_reason=stop、HTTP200成功，总输出2024；其他原生工具也有2024，而GuideLLM强制忽略EOS的原组为2048。这里只陈述实际不同输出及已证明的策略差异，不把最大128当实测，不凭一次差异断言全部数值变化的原因。AISBench本引擎8组均取得16/16原生完整报告，没有复现SGLang首组的停滞；其构造器为max-only，审查没有发现隐式ignore_eos或min-token参数，见 [AIS输出策略审查](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/ais_output_policy_review.md)。

SGLang官方bench在随机组原生合计输入8160，GSM8K1180，其同源逐请求server usage分别8529、1212；官方loader默认thinking模板估算与实际关闭thinking请求、服务有效tokenizer存在差异。8组整体标indeterminate，同时保留可用的TTFT/输出率等原生值。vLLM实际CPU tokenizer为Transformers5.16.1/tokenizers0.23.2，远端同文件/渲染文本下的旧Qwen2规则计数8529，与真实usage一致；原本地8192仍只是本地文件规则估算，不能写为服务实测。见 [vLLM实际tokenizer诊断](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/remote/20261027T190444967065.json) 与 [精确5.12.1规则因果复现](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/tokenizer-rule-diagnosis.json)；后者不能冒称为5.16.1的单变量版本实验。

## 本工具的独立核验

8组各81项核验通过：原始整数ns到每请求TTFT/E2E/TPOT、last-output/drain，均值/样本标准差/离散分位，ITL事件间隔数量与望远镜均值，以及正式overall窗口、服务usage总数和吞吐。未独立重建未持久化的逐ITL分位或标准差。包括104token自然stop的不同分母场景；这些全成功组仍不能验证非零失败/取消cohort，亦不能替代空成功mean的typed事实红绿验证。

本轮正式源为standard-window-v13。之前SGLang七工具原组保持v12，不将v13事后回写。每个源与输入hash、未知项与原生字段含义均按原报告保留。每组16请求与两次重复适合查功能/完整性/口径，不能证明GPU饱和能力或稳定p99。

## 可追溯文件

- [原始56组矩阵和原生来源SHA256](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/report.json)
- [56个独立行与648项核验](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/independent-audit.json)
- [源身份与原生源码稳定性](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/source-identities.json)
- [GuideLLM实际请求参数及独立可比性状态](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/comparability-audit.json)
- [原正式文本跨本地tokenizer环境核查](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/local-tokenizer-version-check.json)
- [修正后实际adapter配置到原生payload的32条证明](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/guidellm-native-policy-builder-corrected-ready.json)
