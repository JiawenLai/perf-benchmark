# 43 项 normalization：真实服务结果

2026-10-28；模型 `Qwen3.5-4B`，上下文 32,768。验证所选完整 Session/可装入的源行能否通过本工具发到真实端点并取得正式结果，不评测答案质量、工具调用正确率或容量排名。

SGLang 原轮：**37 PASS、5 FAIL、1 完整图上下文不支持**。其后独立轮修复 Terminal、修复 Responses 预算终态后，逐项最新功能状态为 **39 PASS、3 FAIL、1 上下文不支持**；这不是重新执行的一轮 43 项 v13 测试，旧轮结果和旧测量合同保持原样。vLLM v13 **单轮43项：38 PASS、4 FAIL、1 完整图上下文不支持**；AgentX根诊断另PASS，不计完整图通过。全部仅一次，无自动重跑。

表中源文件相对 `repository/datasets/`；`@` 后为该档案 SHA-256 前 12 位，完整 SHA、配置、原始 Run ID、上游记录、选中原 index 与正文来源见原轮 `manifest.json` / `formal-evidence.json`。PASS 仅表示所选场景的请求终态成功。空白后续轮记“未另跑”，不表示最新代码已逐项重测。

| plugin | 真实输入档案 @ SHA12；上游/来源 | SGLang 原轮 | 后续独立轮 | vLLM |
| --- | --- | --- | --- | --- |
| `agentx` | `agentx/data.parquet` @b9273dfd1a87；semianalysisai/cc-traces-weka-062126-256k 8fecd2fc（trace→官方sonnet重建） | 不支持32k；根请求PASS | 未另跑 | 不支持32k；根请求PASS |
| `arena_hard` | `arena_hard/sample.jsonl` @e9e6cb60c1ba；lmarena-ai/arena-hard-auto-v0.1 | PASS | 未另跑 | PASS |
| `azure-2024` | `azure_2024/data.parquet` @33a6cd32517b；Azure/AzurePublicDataset dataset-llm-2024 code_1week（真实trace→合成正文） | PASS | 未另跑 | PASS |
| `belebele` | `belebele/sample.jsonl` @ce64171fc2ed；facebook/belebele | PASS | 未另跑 | PASS |
| `bfcl` | `bfcl/sample.jsonl` @87ac68518425；gorilla-llm/Berkeley-Function-Calling-Leaderboard | PASS | 未另跑 | PASS |
| `bigcodebench` | `bigcodebench/sample.jsonl` @cfb32f34109e；bigcode/bigcodebench | PASS | 未另跑 | PASS |
| `burstgpt` | `burstgpt/data.parquet` @79ab77a4c3ba；HPMLL/BurstGPT v2.0 without_fails_3（真实trace→合成正文） | PASS | 未另跑 | PASS |
| `cruxeval` | `cruxeval/sample.jsonl` @1921651f6341；cruxeval-org/cruxeval | PASS | 未另跑 | PASS |
| `ds1000` | `ds1000/sample.jsonl` @af5ee671833d；xlangai/DS-1000 | PASS | 未另跑 | PASS |
| `embedding` | `embedding/sample.jsonl` @5312db87ed2d；sentence-transformers/all-nli | FAIL HTTP400 | 未另跑 | FAIL HTTP404 |
| `frames` | `frames/sample.jsonl` @d0370fa75933；google/frames-benchmark | PASS | 未另跑 | PASS |
| `global_mmlu` | `global_mmlu/sample.jsonl` @7c36d9c29ed6；CohereLabs/Global-MMLU | PASS | 未另跑 | PASS |
| `gsm8k` | `gsm8k/test-00000-of-00001.parquet` @ee7b8da9e381；openai/gsm8k | PASS | 未另跑 | PASS |
| `helpsteer3` | `helpsteer3/sample.jsonl` @1327e2a34c99；nvidia/HelpSteer3 | PASS | 未另跑 | PASS |
| `hermes_fc` | `hermes_fc/sample.jsonl` @929ea6114fad；NousResearch/hermes-function-calling-v1 | PASS | 未另跑 | PASS |
| `hotpot_qa` | `hotpot_qa/sample.jsonl` @f69789664bfa；hotpotqa/hotpot_qa | PASS | 未另跑 | PASS |
| `ifeval` | `ifeval/sample.jsonl` @017eefb72e78；google/IFEval | PASS | 未另跑 | PASS |
| `instructcoder` | `instructcoder/sample.jsonl` @967013414423；likaixin/InstructCoder | PASS | 未另跑 | PASS |
| `livecodebench` | `livecodebench/sample.jsonl` @290a4606b6a3；livecodebench/code_generation_lite | PASS | 未另跑 | PASS |
| `longalpaca` | `longalpaca/sample.jsonl` @bf1695f01877；Yukang/LongAlpaca-12k | PASS | 未另跑 | PASS |
| `longbench_v1` | `longbench_v1/sample.jsonl` @9b640705a1f9；THUDM/LongBench (data.zip) | PASS | 未另跑 | PASS |
| `longbench_v2` | `longbench_v2/sample.jsonl` @21cd007d7173；THUDM/LongBench-v2 | PASS | 未另跑 | PASS |
| `longwriter` | `longwriter/sample.jsonl` @f0b7b036d60a；zai-org/LongWriter-6k | PASS | 未另跑 | PASS |
| `math_500` | `math_500/sample.jsonl` @bc1deb1867d1；HuggingFaceH4/MATH-500 | PASS | 未另跑 | PASS |
| `mbpp` | `mbpp/sample.jsonl` @1e9869ae50d9；google-research-datasets/mbpp | PASS | 未另跑 | PASS |
| `mmlu_pro` | `mmlu_pro/sample.jsonl` @c74385e3178d；TIGER-Lab/MMLU-Pro | PASS | 未另跑 | PASS |
| `mooncake` | `mooncake/data.parquet` @108e39f4782f；kvcache-ai/Mooncake 7faef38 FAST25（真实trace→合成正文） | PASS | 未另跑 | PASS |
| `multihop_rag` | `multihop_rag/sample.jsonl` @112573358796；yixuantt/MultiHopRAG | PASS | 未另跑 | PASS |
| `nemotron_agentic` | `nemotron_agentic/sample.jsonl` @d79411bac771；nvidia/Nemotron-Agentic-v1 | PASS | 未另跑 | PASS |
| `numinamath_cot` | `numinamath_cot/sample.jsonl` @fac5e6dc6824；AI-MO/NuminaMath-CoT | PASS | 未另跑 | PASS |
| `openai-messages` | `openai_messages/sample.jsonl` @3655e41b786d；本地真实 SWE-bench OpenAI 快照（swe_bench_openai_new_matched_v6） | FAIL HTTP400 | 未另跑 | FAIL HTTP400 |
| `openai-responses` | `openai_responses/sample.jsonl` @3f2860677ab3；openai/gsm8k (remapped question→input) | FAIL IncompleteResponse（cap32） | cap256仍FAIL；v13原cap32 PASS，非文本指标仍unavailable | FAIL ProtocolError（HTTP200；缺usage） |
| `openqa` | `openqa/sample.jsonl` @83f9727f9170；本地历史 open_qa.jsonl；未固定公开上游版本 | PASS | 未另跑 | PASS |
| `qwen-bailian` | `qwen_bailian/data.parquet` @16be5a750f68；alibaba-edu/qwen-bailian-usagetraces-anon 5f7439c51e（真实trace→合成正文） | PASS | 未另跑 | PASS |
| `rerank` | `rerank/sample.jsonl` @741554c0e240；mteb/scidocs-reranking | FAIL HTTP400 | 未另跑 | FAIL HTTP404 |
| `servegen` | `servegen/data.parquet` @f8680a7e3de3；alibaba/ServeGen d70c8b2 language/m-small（统计画像→合成正文） | PASS | 未另跑 | PASS |
| `sharegpt` | `sharegpt/sample.jsonl` @4a741f4a8730；HuggingFaceH4/ultrachat_200k train_sft → ShareGPT schema | PASS | 未另跑 | PASS |
| `swebench_verified` | `swebench_verified/sample.jsonl` @d3ccdd227ebb；SWE-bench/SWE-bench_Verified | PASS | 未另跑 | PASS |
| `terminalbench_traj` | `terminalbench_traj/sample.jsonl` @9e73cb5ba5f7；yoonholee/terminalbench-trajectories | FAIL 准备阶段 step has no text | 过滤顺序修复后 PASS（单轮；cap32） | PASS |
| `toolace` | `toolace/sample.jsonl` @ef8a513c5c42；Team-ACE/ToolACE | PASS | 未另跑 | PASS |
| `toucan` | `toucan/sample.jsonl` @73239e59cd65；Agent-Ark/Toucan-1.5M | PASS | 未另跑 | PASS |
| `tracelab` | `tracelab/sample.jsonl` @156fd3a4174a；uw-syfi/TraceLab@v0.0.2 | PASS | 未另跑 | PASS |
| `wildbench` | `wildbench/sample.jsonl` @2335515ed286；allenai/WildBench | PASS | 未另跑 | PASS |

## 失败与限制

- **embedding / rerank**：原生 `/v1/embeddings`、`/v1/rerank` 各 HTTP400、零输出事件、缺 usage；原 Run 分别 `run-849b63ad58fa` / `run-737a4b7247b1`。当前为生成用途的 Qwen 服务，没有在本轮部署 embedding/rerank 任务模型；该失败不能证明所有服务或 normalization 不支持。正式执行器未保存上游错误正文，具体服务错误分类保留不确定。使用真实 AllNLI / SciDocs 档案，不是人工 fixture，也没有转成 chat 规避原生端点。
- **openai-messages**：原 Run `run-795bc86d52f3` HTTP400、无 usage；16/16 原始 SWE 快照在相同远端 Qwen 模板离线复现 `System message must be at the beginning.`，源内存在中途 system 消息。保留原 roles、tools 和工具结果，没有删改正文获得通过；这是当前模型模板限制。
- **TerminalBench**：原档案 SHA `9e73cb5ba5f78e5233ae42abc323688eec786b0127d19dd009107887e2d97ac3`。原 index10 声明输入1,689,543 >既有 max_isl20,000，但旧代码先解析其空 system step，错误中断可用行。修复仅把既有声明长度过滤提前；范围内坏数据仍严格拒绝。对应回归先红后绿，250项 normalization/E2E 通过。单次真实后续 `run-50087256c92f` HTTP200、usage5120/32、PASS。原失败未覆盖。
- **Responses：三轮分开保留**：原 cap32 `run-71d3b99f7630` HTTP200，finish=incomplete、usage75/30、非文本；唯一预算单变量 cap256 后续 `run-9c46e6cf8774` 仍旧 IncompleteResponse，usage75/254。v13修复后的独立原 cap32 轮 `run-ad11394042b4` HTTP200、Attempt/Turn succeeded，明确 `incomplete_reason=max_output_tokens`、`response_error=false`、usage75/30/105、cached0。这属于合法预算耗尽终态；旧 decoder 一概把非completed拒为失败是本工具 bug。v13保留 finish=incomplete、原始 clocks、non_text；TPOT及非文本 token 时序仍 unavailable/non_text_output，不伪造为文本性能通过。原轮未保存 incomplete_details，不能仅凭30/32反推原始 reason；新轮才有正式明确字段。
- **AgentX**：两完整归档图峰值 input+output 分别252,709 /149,837，均超32k；仍为完整图不支持。原 index0、458 input估算/20 output预算的根请求协议 diagnostic 成功不代替完整图验收。后来的六请求因果闭合前缀专项属于另一个对照，详见 `agentx_findings.md`，不回写本表完整图状态。
- **TraceLab**：原首行35,522 input +30 output超上下文，按预定规则选原 index1 的完整行31,186 input /318 output，不截正文、不改目标token。该PASS只覆盖这条可装入源行。其他数据集取第一个完整 Session，ShareGPT保留该 Session 多轮；不是每个归档行全跑。
- **真实来源边界**：自然语言/代码集来自本地真实归档；ShareGPT、Responses等明确记录schema映射；trace类以真实长度/依赖/画像驱动合成正文，不冒充真实用户原文。OpenQA只有本地历史来源，不能宣称公开官方版本。多数旧HF档案没有在此次重新固定revision，证据是已存档bytes+SHA和既有来源记录；不能把全部档案称为逐行新下载核验。
- **工具和多模态边界**：BFCL、Hermes、Nemotron、ToolACE、Toucan原生tools结构保留，PASS不证明生成了正确函数调用。本表未执行多模态媒体准确性验收。通用文本输出cap32仅作功能验证；有声明输出预算的prepared/trace行保留原预算，不把所有请求都改成32。
- **tokenizer 边界**：vLLM镜像CPU诊断已显示 Transformers5.16.1 / tokenizers0.23.2、Qwen2Tokenizer，重写后的pre-tokenizer regex缺少`\p{M}`；相同16条冻结输入模板后总数8,529，本地4.57.6为8,192。证据 `remote/20261027T190444967065.json`。该CPU诊断没有推理；本轮每Turn的真实server usage另行保留。39项共同有usage的场景中33项输入计数与SGLang一致，5项tools和Terminal不同，不能据随机输入CPU总数一致推断所有复杂消息的服务渲染完全相同；详见vLLM事实。缺失usage不填估算或零。

## vLLM 单轮正式事实与未解决问题

部署为vLLM0.29.0、V2、cache OFF、32k/8seq、GPU利用率配置0.80，容器 `1ee21e7fa6b3`；WSL pinned memory官方opt-in已通过实际GPU读回。43项产生46个Turn/46个Attempt（ShareGPT含多轮），42 succeeded、4 failed；全部attempt_no=1。42个Turn有实际usage，合计48,637输入/2,982输出tokens；其余4个缺失，不填零。39项transport成功包括AgentX根诊断，完整场景PASS为38。measurement状态39 recorded、4 indeterminate，仍逐指标保留不可用reason。

| 失败plugin | Run ID | 事实与判定 |
| --- | --- | --- |
| embedding | `run-eaa7ac5919d4` | 原生端点HTTP404、0事件、缺usage；未部署该任务，确切服务错误正文未保存。 |
| rerank | `run-40b3744b5399` | 原生端点HTTP404、0事件、缺usage；不转成chat规避。 |
| openai-messages | `run-97a47be2c9d5` | HTTP400、0事件、缺usage；与SGLang同一原始快照，仍保留Qwen中途system模板限制。 |
| openai-responses | `run-160f76008214` | HTTP200、32个non_text事件后ProtocolError；原Run无usage、finish_reason/incomplete_reason/response_error均未知。唯一同请求外部probe确认type=completed而status=incomplete/max_output_tokens、error缺席、服务报告75/32/107；严格拒绝正确，但提前拒绝丢失事实是本工具bug。窄fix全套检查通过，另一次正式`run-c7f206df8beb`仍ProtocolError并完整保留上述事实；原Run不回填，此项不改PASS。 |

跨引擎39项共同有实际输入usage，其中33项相同；差异为BFCL vLLM357/SGLang368、Hermes1481/1527、Nemotron3070/3154、ToolACE2471/2527、Toucan1280/1320、Terminal5124/5120。两边档案和配置没有为通过而改写；这些实际服务计数差异尚未定位到server工具/schema/模板处理的具体路径，不认定为本工具bug，也不宣称这6项token负载完全相等。完整对照数组在 `offline-audit.json`。

推理循环已结束并释放窗口；后续summarize/审计/本文更新均为离线，没有追加health/metrics或推理以干扰七工具窗口。

## 来源核验和测量证据

新增四项使用真实官方少量样本，详细验证在 `normalization_sources.json`：Frames `google/frames-benchmark@58d9fb6330f3ab1316d1eca12e5e8ef23dcc22ef` 首8行Prompt/Answer；CRUXEval `cruxeval-org/cruxeval@b96af0450242eb4da433032b90998f25588a5d0f` 首8行对象；HelpSteer3 `nvidia/HelpSteer3@f6d145777bcbde96137596340fab89793acd1031` validation首8行对象；LongWriter `zai-org/LongWriter-6k@0db15c0624f19d63e2efe1021595af933cc5b6cc` 官方Range首8行逐字节相等（未下载/哈希全量集）。本表没有拿 examples 人工 fixture 当真实源。

原轮 formal-evidence 分开记录请求终态与 measurement availability：38个 transport成功包含AgentX根diagnostic，但完整场景PASS只有37；measurement状态38 recorded、4 indeterminate、1 recorded_with_unavailable。后者是原Responses非文本输出，4项indeterminate包括无HTTP的Terminal和三项HTTP拒绝。recorded不代表所有指标可用，也不代表质量通过。每个Turn/Attempt的实际usage和不可用reason保留在同源Reader导出中。

证据目录均相对仓库 `.scratch/real-serving-2026-10-28/`：

- `normalization-sglang-ready/{manifest.json,real-inference-results.json,formal-evidence.json}`：原43项；各plugin目录保留SQLite/Parquet和配置。
- `normalization-sglang-terminal-fix/`、`normalization-sglang-responses-cap256/`：预先授权的两次单假设后续，各一次。
- `responses-budget-v13/{real-inference-results.json,budget-semantic-evidence.json}`：v13独立Responses轮。旧 `normalization-diagnosis.json` 的Responses判断是修复前历史意见，已被该字段证据与合法预算终态语义纠正；不把旧判断当当前结论。
- `normalization-vllm-v13-ready/`：先43/43 prepared_only，再执行一次完整43项；schema22、standard-window-v13。`manifest.json`、`preparation-verification.json`、`execution-provenance-vllm.json`保留源码/native hash及diff（准备→执行零变动）、与SGLang相同档案及原index。`real-inference-results.json`、`formal-evidence.json`、`offline-audit.json`保留真实单轮及离线审计，各plugin有正式SQLite/Parquet。旧vllm-ready未覆盖。
- `remote/20261027T185326362619.json`：vLLM首次UVA启动失败，发生于压测前；`remote/20261027T185725293603.json`：WSL pinned memory opt-in的UvaBuffer真实GPU读回通过。当前采用保留V2的官方 `VLLM_WSL2_ENABLE_PIN_MEMORY=1`，部署状态另验；详见 `vllm_uva_findings.md`。

本轮实际使用的命令（43项仅一次；随后离线汇总）：

```bash
uv run --no-sync python benchmarks/real_serving_validation_2026_10_28/normalization_matrix.py run \
  --prepared .scratch/real-serving-2026-10-28/normalization-vllm-v13-ready --timeout 600
uv run --no-sync python benchmarks/real_serving_validation_2026_10_28/normalization_matrix.py summarize \
  --prepared .scratch/real-serving-2026-10-28/normalization-vllm-v13-ready
```

四项vLLM原轮失败保留为失败。矩阵后执行一次独立外部Responses诊断及一次修复后正式事实回归；后者保持严格failed/ProtocolError，同时SQLite/Parquet的Attempt与Turn都保留75/32/107/cached0、incomplete/max_output_tokens、errorMissingNone和32事件/raw clocks。成功均值仍unavailable/no_samples，成功token总量0。事实回归通过不等于transport PASS，旧Run/探针不覆盖。新证据在 `vllm-responses-facts-v13-postfix/postfix-regression-evidence.json`；全部检查和细节见 `responses_vllm_review.md`。
