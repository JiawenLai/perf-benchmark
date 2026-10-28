# AgentX 真实 vLLM 对照：同正文 finite 与 replay 政策差异

2026-10-28。vLLM0.29.0、容器`1ee21e7fa6b3`、32k/8seq、GPU-memory-utilization0.80、prefix cache关闭，官方WSL pinned-memory opt-in保留V2。固定finite AB/BA与20秒replay AB/BA共8个Run全部完成；没有追加轮次。推理结束后立即释放窗口，后续分析无HTTP。

## 同一冻结请求

复用SGLang专项相同的三个真实因果闭合无分叉前缀（A首1、B前4、C首1），不是完整原图；官方v1.0.7固定commit与PYTHONPATH、显式`prompts.corpus=sonnet`不变。两边温度0、thinkingfalse、ignore_eostrue、无随机marker，最多1图/1HTTP在途；原输出预算25/19/69/180/234/25没有裁剪。

新准备目录`agentx-vllm-sonnet-ready`仅继承源对象、离线重建和canonical oracle，没有复制任何SGLang服务tokenize/native结果。vLLM实际`/tokenize`预检输入为396/396/28,942/29,144/29,538/460，加原预算全部装入32k；与随后两工具实际usage一致。每个official原生raw payload均经逐条canonical hash守卫核对，全部一致。

## finite：同负载、同请求顺序

每个Run均6成功、88,876输入/552输出tokens，实际HTTP峰值1。原生指标分别为official TTFT/ITL/output_token_throughput与本工具ttft/TPOT/workload_completion，保留各自正式时钟分母。

| 轮次 | 工具 | 成功数 | TTFT均值 ms | token ITL均值 ms | 原生TPS |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 AB | official | 6 | 2090.422 | 16.458 | 23.974555 |
| 1 AB | ours | 6 | 2085.116 | 16.204 | 24.125491 |
| 2 BA | ours | 6 | 2063.349 | 16.395 | 24.244462 |
| 2 BA | official | 6 | 2089.290 | 16.386 | 24.056955 |

official TPS的显式phase请求窗口为23.024411 /22.945547秒；native `benchmark_duration`内容跨度另为23.021475328 /22.943265792秒。两字段不互换。本工具自己的内容跨度诊断为22.875099625 /22.765902667秒，不替代正式TPS。

表中各值的准确来源如下，已离线核对per-Turn均值与正式Trial字段相等：

| 项目 | 正式源字段 / 窗口 |
| --- | --- |
| official TPS | `official/native/agentx.json → output_token_throughput.avg`；分母`PhaseRecordsStats.requests_end_ns - start_ns`。 |
| ours finite TPS | `ours/formal-facts.json → facts.trial_overall_metrics[trial_id].workload_completion.statistics.value`；`overall`窗口22.880362959 /22.768086084秒。finite没有`agentx_profiling`指标。 |
| official TTFT / ITL | `time_to_first_token.avg` / `inter_token_latency.avg`，两者单位均ms。 |
| ours TTFT / token ITL | Trial `overall/ttft.am`原单位s，表中乘1000；Trial `overall/tpot.am`原单位ms。 |

另行内容跨度重算的诊断TPS为24.131042446 /24.246787315，与表中正式24.125491409 /24.244462093明确分开，未改名为原生指标。

在所验证的共同边界下，没有发现本工具重建、实际usage、TTFT或token归一化ITL公式错误。两轮仅用于可追溯客户端/口径核查，不用微小差值宣称性能优化，也不从这份专项给推理引擎总体排名。

## replay：相同源池和正文，不同抽样/停止政策

| 轮次 | 工具 | 成功 / 取消 | 成功输出tokens | 原生TPS分母 s | 原生TPS |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 AB | official | 4 / 1 | 293 | 20.005463 | 14.645999 |
| 1 AB | ours | 8 / 0 | 602 | 23.954396958 | 25.131086 |
| 2 BA | ours | 8 / 0 | 602 | 23.762388708 | 25.334153 |
| 2 BA | official | 4 / 1 | 293 | 20.005627 | 14.645879 |

本工具取正式`agentx_profiling/agentx_output_token_throughput`；official取消数来自原生PhaseRecordsStats，成功每请求文件不含取消请求的usage，不能填零。

与SGLang专项一样，本工具`graph_stream`有放回choice得到C、A、A、C、B，official冻结sequential得到A、B；本工具20秒停止新图后drain约3.954/3.762秒，official默认截止取消第五条在途请求。公共源actual usage仍相同。population和原生窗口均不同，所以这组TPS不能用于客户端吞吐排名；同seed或同20秒标签不等于同调度。

原生official TPS逐轮可由`PhaseRecordsStats.requests_end_ns - start_ns`精确重现；本工具602除以正式23.954396958/23.762388708秒也精确重现派生TPS。后者符合当前文档明确的包含drain合同，没有据此修改公式或版本。详细公式映射及最小同事实oracle沿用[同源SGLang专项](agentx_findings.md)，不把通用事件ITL混作token归一化ITL。

## 完整证据

均相对仓库`.scratch/real-serving-2026-10-28/`：

- `agentx-vllm-sonnet-ready/{manifest.json,vllm-execution-provenance.json}`：冻结源/版本、显式sonnet、模型部署声明、native扩展SHA、v13/schema22。native扩展在八组期间未变。
- `agentx-vllm-sonnet-ready/tokenize-preflight-vllm/`：真实端点六条预检、token IDs、请求/响应hash。它不是推理请求，不借用SGLang输出。
- `agentx-vllm-sonnet-paired/runs.json`：固定8组命令、配置hash、开始/结束、原生exit与状态，无重跑。
- 每组`official/native/`和`actual-payload-audit.json`：原报告、每请求native JSONL、真实payload原始hash；每组`ours/{result.sqlite,formal-facts.json}`及封存Parquet：同源Reader正式Attempt/Turn/usage/availability/窗口。
- `comparison-analysis.json`：两工具每请求usage/身份/时间线、原生分母、cancel/drain及source顺序；`offline-audit.json`核对8组完成、全部payload守卫、finite顺序与usage、HTTP峰值1、原生TPS分母。

本页没有覆盖旧SGLang结果、没有把外部诊断替代正式Run，也不声称官方900秒场景、完整原图或submission成绩通过。
