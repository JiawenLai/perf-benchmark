# 自然EOS修正后的双方真实服务对照

此前七工具原始矩阵均保持不变，GuideLLM原组实际ignore_eos=true与计划不等价。这里是预先固定的新对照：每引擎16个独立组，随机/GSM8K × C1/C4 × R1/R2 × perf-benchmark/GuideLLM，R1顺序ours→GuideLLM，R2反序。每组原16条输入、temperature0、关闭thinking、最大输出128、保留自然EOS；不得重试到通过。

表中“补充原判定”指本次双方补充的冻结driver结果，“ULP后审”是同一报告的独立离线派生，均不改写七工具历史。原生formatter离线证明请求体只改变ignore_eos一个字段；在线双方使用共同的新standard-window-v13/schema22源，包含Responses失败事实收口修复。因此不能把新旧整体延迟变化归因为EOS开关，更不能把旧不等价组和新组拼成同一Trial。

## 完成状态

- SGLang：16/16组已有原生结果；完整性通过16，失败0，indeterminate 0。GuideLLM 8/8组已记录请求体均显式ignore_eos=false，continuous_usage_stats=true保留8/8组。本工具8组共648项独立公式检查全部通过。
- vLLM：16/16组进程完成；冻结driver原判定为13通过/2失败/1读取未定。离线ULP读取修正后单独派生为13通过/3失败/0未定；没有回写原状态。8组GuideLLM的125条已记录成功请求体均显式ignore_eos=false且continuous_usage_stats=true，缺失终态不补齐。本工具8组648项独立公式核验全部通过。

## 条件与指标含义

已完成的引擎均核对实际cache OFF、Qwen3.5-4B、同一16条冻结输入及准确tokenizer文件；正式比较关闭observation、DCGM状态相同，无并行压测。共同源码patch为706dc6d840c15d5990a4d3bad991d374820d68a5d331968687d27c8425d7fa9f，实际native为6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72。服务启动与具体身份独立留档；SGLang早期probe因health503整体failed，后续health200与两种推理passed各自保留，没有改写原probe。

表中是每个独立原生Trial的主统计：TTFT/TPOT为ms，E2E为s，请求率req/s，输出率tok/s；输入/输出是该组实测原生总数。GuideLLM TPOT为token加权，输出率用其内部输出事件跨度；本工具使用正式overall窗口。GuideLLM还保留原生continuous_usage_stats=true。这些字段的窗口/权重没有统一，不作绝对工具或引擎性能排名，也不合并两次重复。

## 随机输入 C1

| 引擎 | 工具 | 重复 | 提交 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 补充原判定 → ULP后审 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-random-c1-ours/results.sqlite) | 1 | 16 / 16 / 0 | 8529 / 2048 | 106.362 | 2.079 | 15.534 | 0.480 | 61.482 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-random-c1-guidellm/benchmarks.json) | 1 | 16 / 16 / 0 | 8529 / 2048 | 114.870 | 2.076 | 15.441 | 0.481 | 62.232 | 通过 → 同原 |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-random-c1-ours/results.sqlite) | 2 | 16 / 16 / 0 | 8529 / 2048 | 107.708 | 2.063 | 15.396 | 0.484 | 61.948 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-random-c1-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 8529 / 2048 | 127.618 | 2.091 | 15.457 | 0.478 | 61.952 | 通过 → 同原 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-random-c1-ours/results.sqlite) | 1 | 16 / 16 / 0 | 8529 / 2048 | 104.991 | 2.105 | 15.747 | 0.474 | 60.731 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-random-c1-guidellm/benchmarks.json) | 1 | 15 / 15 / 0 | 7994† / 1920 | 120.008 | 2.116 | 15.710 | 0.472 | 61.309 | 读取未定 → 请求不足/完整性失败 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-random-c1-ours/results.sqlite) | 2 | 16 / 16 / 0 | 8529 / 2048 | 106.930 | 2.107 | 15.749 | 0.474 | 60.657 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-random-c1-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 8529 / 2048 | 123.069 | 2.124 | 15.747 | 0.471 | 61.139 | 通过 → 通过 |

## 随机输入 C4

| 引擎 | 工具 | 重复 | 提交 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 补充原判定 → ULP后审 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-random-c4-ours/results.sqlite) | 1 | 16 / 16 / 0 | 8529 / 2048 | 298.502 | 2.448 | 16.927 | 1.630 | 208.689 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-random-c4-guidellm/benchmarks.json) | 1 | 16 / 16 / 0 | 8529 / 2048 | 303.568 | 2.467 | 17.022 | 1.613 | 215.638 | 通过 → 同原 |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-random-c4-ours/results.sqlite) | 2 | 16 / 16 / 0 | 8529 / 2048 | 321.018 | 2.461 | 16.852 | 1.622 | 207.626 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-random-c4-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 8529 / 2048 | 335.788 | 2.476 | 16.840 | 1.603 | 217.303 | 通过 → 同原 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-random-c4-ours/results.sqlite) | 1 | 16 / 16 / 0 | 8529 / 2024 | 272.713 | 2.478 | 17.555 | 1.595 | 201.705 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-random-c4-guidellm/benchmarks.json) | 1 | 16 / 16 / 0 | 8529 / 2024 | 302.304 | 2.506 | 17.547 | 1.572 | 209.007 | 通过 → 通过 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-random-c4-ours/results.sqlite) | 2 | 16 / 16 / 0 | 8529 / 2024 | 295.385 | 2.500 | 17.548 | 1.581 | 200.031 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-random-c4-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 8529 / 2024 | 280.346 | 2.483 | 17.542 | 1.586 | 209.014 | 通过 → 通过 |

## GSM8K C1

| 引擎 | 工具 | 重复 | 提交 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 补充原判定 → ULP后审 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-gsm8k-c1-ours/results.sqlite) | 1 | 16 / 16 / 0 | 1212 / 2048 | 61.000 | 2.024 | 15.455 | 0.493 | 63.161 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-gsm8k-c1-guidellm/benchmarks.json) | 1 | 16 / 16 / 0 | 1212 / 2048 | 71.112 | 2.032 | 15.436 | 0.492 | 63.399 | 通过 → 同原 |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-gsm8k-c1-ours/results.sqlite) | 2 | 16 / 16 / 0 | 1212 / 2048 | 50.359 | 2.010 | 15.433 | 0.497 | 63.579 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-gsm8k-c1-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 1212 / 2048 | 64.424 | 2.013 | 15.341 | 0.496 | 64.176 | 通过 → 同原 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-gsm8k-c1-ours/results.sqlite) | 1 | 16 / 16 / 0 | 1212 / 2048 | 66.910 | 2.063 | 15.717 | 0.484 | 61.966 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-gsm8k-c1-guidellm/benchmarks.json) | 1 | 15 / 15 / 0 | 1106 / 1920 | 77.177 | 2.074 | 15.722 | 0.482 | 62.465 | 失败 → 请求不足/完整性失败 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-gsm8k-c1-ours/results.sqlite) | 2 | 16 / 16 / 0 | 1212 / 2048 | 55.251 | 2.051 | 15.716 | 0.487 | 62.323 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-gsm8k-c1-guidellm/benchmarks.json) | 2 | 15 / 15 / 0 | 1106 / 1920 | 69.793 | 2.065 | 15.706 | 0.484 | 62.504 | 失败 → 请求不足/完整性失败 |

## GSM8K C4

| 引擎 | 工具 | 重复 | 提交 成功 失败 | 输入 输出token | TTFT | E2E | TPOT | 原生请求率 | 原生输出率 | 补充原判定 → ULP后审 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-gsm8k-c4-ours/results.sqlite) | 1 | 16 / 16 / 0 | 1212 / 2048 | 154.990 | 2.260 | 16.576 | 1.766 | 225.997 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r01-gsm8k-c4-guidellm/benchmarks.json) | 1 | 16 / 16 / 0 | 1212 / 2048 | 161.975 | 2.274 | 16.617 | 1.749 | 234.833 | 通过 → 同原 |
| SGLang | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-gsm8k-c4-ours/results.sqlite) | 2 | 16 / 16 / 0 | 1212 / 2048 | 136.174 | 2.240 | 16.567 | 1.781 | 227.962 | 通过 → 同原 |
| SGLang | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/r02-gsm8k-c4-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 1212 / 2048 | 129.796 | 2.235 | 16.568 | 1.777 | 236.423 | 通过 → 同原 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-gsm8k-c4-ours/results.sqlite) | 1 | 16 / 16 / 0 | 1212 / 2048 | 160.625 | 2.321 | 17.012 | 1.720 | 220.173 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r01-gsm8k-c4-guidellm/benchmarks.json) | 1 | 16 / 16 / 0 | 1212 / 2048 | 169.272 | 2.332 | 17.022 | 1.706 | 228.960 | 通过 → 通过 |
| vLLM | [perf-benchmark](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-gsm8k-c4-ours/results.sqlite) | 2 | 16 / 16 / 0 | 1212 / 2048 | 161.000 | 2.317 | 16.976 | 1.723 | 220.589 | 通过 → 通过 |
| vLLM | [GuideLLM](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/r02-gsm8k-c4-guidellm/benchmarks.json) | 2 | 16 / 16 / 0 | 1212 / 2048 | 149.992 | 2.307 | 16.979 | 1.724 | 229.796 | 通过 → 通过 |

## 解读边界

本补充首先验证本次比较adapter修复后，双方实际输出策略一致、请求事实完整、正式指标可追溯。输出总数来自server usage与原生报告，任何早停都保留，不按128上限补成2048。若原生报告不足16条，保留其计数与数值并标完整性失败，不从服务器HTTP200头或诊断日志补全。GuideLLM末次终态交接竞态仍是独立风险，EOS修正并未修复其上游调度器。

本工具独立核验覆盖原始整数ns→每请求TTFT/E2E/TPOT、last-output/drain、分布统计、overall窗口、usage总数与吞吐；ITL仅独立校验事件数/望远镜均值，未重建不可用的逐间隔分位或标准差。全成功样本不证明非零失败/取消cohort语义；每组16请求、两次重复不证明GPU饱和或稳定p99。

随机本地模板估算8192与服务usage8529分开记录；实际完整GSM8K组服务输入1212。有效tokenizer规则差异的旧诊断与SGLang官方bench输入合计差异不被新对照抹掉。原GuideLLM EOS策略不等价组及原vLLM GSM/C1两组15/16结果同样保留，见 [原SGLang七工具报告](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md)、[原vLLM七工具报告](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md)。

## 离线读取精度修复

† vLLM随机C1第1次GuideLLM的原生请求总数/成功数均为15，processing_requests=1；官方prompt total_sum原值为7993.999999999999。旧读取器因它不是精确整数而抛错，原始driver留下indeterminate和原错误。本表†行取自单独postfix派生：只把距7994恰好1个machine ULP的浮点尾差读为整数7994，原生文件及该浮点原值均保留。原生15条整数prompt事实之和7994是独立交叉核验，没有拿它覆盖正式total_sum，也没有补第16请求。

读取规则拒绝真实小数、2ULP偏差、负值、粗精度half-count及非零变零；bool/缺失/非有限数继续为unknown，显式0保留0，整数避免先转float丢精度。真实精简fixture与边界测试旧版4失败/21通过，修复后连同已有adapter测试33项通过。只有benchmark读取器改变，生产/native未动；所有原native文件、原normalized视图、原report及原错误均核对SHA不变。旧读入错误修复后，该组因15/16请求仍判失败，其它7个已存在GuideLLM派生视图逐字段不变。

- [独立postfix派生和原/后状态](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/postfix-count-audit/audit.json)
- [修复、原始文件不变与红绿证据](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/guidellm-count-ulp-fix/validation.json)
- [读取修复前来源](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/guidellm-count-ulp-fix/before.json) / [读取修复后来源](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/guidellm-count-ulp-fix/after.json)

## 可追溯文件

- [预先固定的32组补充计划](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/natural_eos_supplement_plan.json)
- [共同新生产源patch](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/source-natural-eos-facts-v13.patch)
- [464源与实际native冻结记录](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.scratch/real-serving-2026-10-28/responses-fact-preserve-validation/source-freeze.json)
- [原生输出策略审查与证据边界](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/real_serving_validation_2026_10_28/native_output_policy_findings.md)
- [SGLang 原生矩阵](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/report.json)
- [SGLang 独立公式核验](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/independent-audit.json)
- [SGLang 实际请求EOS/usage选项](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/comparability-audit.json)
- [SGLang 执行源身份](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/source-identities.json)
- [SGLang 启动及服务身份](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/sglang-natural-eos-control-v13/launch-identity.json)
- [vLLM 原生矩阵](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/report.json)
- [vLLM 独立公式核验](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/independent-audit.json)
- [vLLM 实际请求EOS/usage选项](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/comparability-audit.json)
- [vLLM 执行源身份](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/source-identities.json)
- [vLLM 启动及服务身份](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/real-serving-2026-10-28/vllm-natural-eos-control-v13/launch-identity.json)
