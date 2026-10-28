# SGLang / vLLM 真实服务验证（2026-10-28）

## 结论与完成状态

本次验证已完成：两引擎原始七工具矩阵、各43项 Normalization、服务/GPU Observation、AgentX、修正 EOS 后32组补充、缓存隔离与真实 E2E 均已执行。已修复五处产品问题、两处对照适配器问题，并锁定 HF CSV 官方资源修复；最终全套 **2986 passed、50 skipped、2 deselected、0 warning**，执行链覆盖率 **95.42%**。常规最终 vLLM 服务健康运行。失败、取消、不支持及未知值原样保留，不据小样本给引擎或工具排性能名次。

SGLang 的逐项最新证据为39项所选请求成功、3项服务/模板限制、1项完整图超上下文（来自原轮次及明确分开的修复复验）；vLLM 原43项单轮为38成功、4失败、1超上下文，其中 Responses 的上游协议矛盾仍严格失败。观察监控两引擎均通过。缓存方面，SGLang Responses 与 vLLM Chat 有正对照及隔离观测；SGLang Chat 缺部分 usage、vLLM Responses 协议失败，均保留 indeterminate。细节与 provenance 限制见下文。

| 问题 | 触发与影响 | 修复及证据 |
|---|---|---|
| TerminalBench 过滤顺序 | 超出声明长度上限、应被过滤的行仍先解析损坏的 steps，导致准备失败 | 先按声明长度过滤；保留范围内的坏行仍严格报错。原始真实归档再次执行成功 |
| Observation 指标名 | Alloy 名称协商把原生冒号指标名改成下划线，现有 PromQL 查不到指标 | 两套部署配置显式采用 UTF-8 名称协商；真实抓取前后对照及 SGLang、vLLM 各 45 秒完整链路通过，两类原生冒号指标均已实测 |
| 空成功样本的 token 均值 | 成功样本数为零时，输入/输出均值错误显示为可用的零 | 返回 unavailable / no_samples；显式零 usage 仍为可用零，缺失 usage 仍为未知；失败请求 usage 不丢失 |
| Responses 输出预算终止 | 服务正常返回 `response.incomplete`、`max_output_tokens`、`error:null`，被当作缺少终态的协议失败 | 识别明确的正常预算终止；保留原始 finish reason 和三个安全标量。缺少终态、错误状态、未知 incomplete 原因仍失败；真实 SGLang 请求及 SQLite/Parquet 往返通过 |
| Responses 失败事实保留 | vLLM 终态事件与 status 矛盾，严格失败分支提前退出，丢掉已经解析的有效 usage 与原因 | 抽取现有私有事实吸收逻辑，仍为 ProtocolError；不处理 output、不置 done、不新增字段。针对性/全套检查通过；真实新 Run 的 Attempt/Turn 保存 75/32/107，SQLite 与 Parquet 一致，成功分母不变 |
| GuideLLM 对照适配器 | 原生 formatter 按 output_tokens_count 自动设置 ignore_eos=true，我们的 adapter 漏覆盖，导致原自然 EOS 等价声明不成立 | 用原生 extras 明确覆盖 false，离线构造与两引擎实际原生请求均核实；固定 32 组补充已完成，原始不等价结果保留 |
| 原生计数浮点尾差 | GuideLLM 原生 token 累计为 7993.999999999999，整数适配器过严而无法解析 | 仅允许严格 1 ULP 计数尾差，保留原值/原错误；真实夹具与边界 33 项通过。单独派生 7994 后仍为 15/16 失败，不补成功，不重发 HTTP |

修复后的测量契约为 **standard-window-v13**，物理 schema 为 22；旧契约结果直接拒绝，不加兼容层或迁移。SGLang 七工具的原始 v12 报告在修复前已导出并保存哈希，不以新公式改写历史结果。修复后的真实复验另存新目录。

## 环境与固定条件

- 已拉取项目 master 至 `f62b0a8feef5224cb95defd26a4379d87956d11e`；本次修复未提交或推送。
- 服务运行于 Windows Docker / WSL2，模型为只读挂载的 `F:\models\Qwen3.5-4B`；单卡 RTX 4070 Ti SUPER 16 GiB，驱动 610.88。客户端为 macOS，经 Tailscale 访问服务。
- SGLang 镜像版本 0.5.20，镜像摘要 `sha256:06e4f2ed21afde4ff513cda65070124e727ba23ccaeff7712b8c40e1097d611f`；vLLM 0.29.0，摘要 `sha256:c2914767605584b6d8f45686b82de173ecc99e781897aa3d0a66dacd72c51ae1`。
- 七工具：perf-benchmark、GuideLLM、AISBench、EvalScope、vLLM bench、AIPerf、SGLang bench。各工具保留原生报告、版本、命令及计时窗口；第二轮反转工具顺序。
- 两个负载：固定随机文本 16 条；GSM8K 官方 test 前 16 条 question。各负载分别测 C1、C4，两次独立重复；stream=true、temperature=0、thinking=false、输出上限 128，尊重自然 EOS。正式比较关闭服务前缀缓存及本工具 Observation；监控单独验证。
- 每引擎预定 56 组、896 个测量请求。每组、每次 Trial 独立呈现，不合并重复 Trial，不拿诊断吞吐覆盖正式指标。样本量适合验证互操作及计算事实，不足以建立稳定性能排名。

## SGLang：七工具、分词与 AgentX

七工具矩阵完成 55 个进程，首个 AISBench 随机 C1 在 11 个原生成功结果后长期无进度，操作取消，未生成最终原生报告。保留部分事实，不补成 16 条，也不填零。后续 AISBench 其他组完成，不能据此归因为整个平台不可用。

47 组原生计数与指标完整性校验通过，8 组 SGLang 原生输入 token 总数无法与服务 usage 对齐，1 组 AISBench 取消而无法定论。其中 GuideLLM 八组后来证实隐含 `ignore_eos=true`，输出策略不等价，完整性通过不能视作公平对照通过。本工具八组全部 16/16 成功，648 项独立请求事实及公式核对通过。[七工具明细](sglang_seven_tool_results.md)；原始报告：`benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/report.json`。

GuideLLM 原生请求率和输出率采用不同窗口。例如随机 C1 第一轮：请求窗口 31.133900 s，输出事件窗口 30.708207 s，原生结果分别为 0.513909 req/s 和 66.692269 tok/s；后者不等于请求率乘每请求输出数。其逐请求输出率均值又是另一字段。八组原始跨度重算均吻合，不能把这个差异判为本工具或 GuideLLM 的公式错误。

随机文本的“512 token”是本地模板目标，不是本次服务实测输入。SGLang 服务 usage 对 16 条输入合计 **8529**；同一 tokenizer.json 直接分词及本地 thinking-off 模板为 **8192**；SGLang 官方 bench 自己记录 **8160**，其输入字段没有采用服务 usage。这三个来源不可混为一个值。

已用相同模型文件、相同渲染模板及单变量实验定位：SGLang 镜像中的 Transformers 5.12.1 重建 Qwen2Tokenizer 时覆盖预分词 regex、丢失 `\p{M}`，使文本 token 边界改变。恢复 regex 即恢复 8192；只改 trim_offsets 仍为 8529。服务实测逐条 usage 与该版本本地重建结果完全一致。这是服务依赖问题，没有通过修改本项目估算值伪装成相同长度，也没有更换服务依赖后重跑出一组更好结果。[上游修复](https://github.com/huggingface/transformers/pull/49116)；证据：`.scratch/real-serving-2026-10-28/tokenizer-rule-diagnosis.json`。

AgentX 使用官方 1.0.7 源码及其实际依赖。初次发现 corpus 设置不一致，已把该批标为不可比较；随后显式设为 sonnet，实际请求 messages/参数语义 6/6 一致后，重新执行预先固定的 AB/BA 组。[AgentX 完整分析](agentx_findings.md)。

- 有限六请求链：双方每次 6/6 成功，输入总量 88876、输出 552；官方 TTFT 均值 2055.33 / 2055.56 ms，本工具 2064.82 / 2062.45 ms。相同事实计算验证通过。
- 有限链官方原生输出率为 24.284 / 24.266 tok/s，使用原生请求阶段窗口；本工具正式 `overall/workload_completion.value` 为 24.2335 / 24.1303 tok/s，使用 overall 窗口。内容跨度诊断另列，不替代任何正式指标。
- 20 秒 replay：官方完成 4 条、本工具完成 8 条。树抽样序列及截止策略不同；官方取消在途，本工具停止发新树并 drain。官方约 14.65 tok/s 与本工具约 25.35 tok/s 的样本集合和窗口不同，不能据此宣称本工具更快或判定公式错误。
- 官方 token ITL 应对照本工具 TPOT；本工具事件 ITL 的分母是输出事件间隔数（N_events−1），token ITL/TPOT 的分母是 completion_tokens−1，多 token 合并输出时数值自然不同。本次没有发现这一差异构成本项目 bug。

## 修正 EOS 后的固定补充对照

只对受影响的 GuideLLM 与本工具补充：两个引擎各四场景 × 两次独立重复 × 两工具，共 16 组/引擎，第二轮反序。GuideLLM 请求参数只改变原生 extras 的 ignore_eos=false，保留其 continuous_usage_stats=true 及原生计时/窗口；双方本轮共同使用含 Responses 事实修复的新冻结源码。它不是旧轮次整体环境只变一个因素的速度因果实验，不把新旧速度差异归因于 EOS。未重跑整套七工具，也不追加到通过。

SGLang 16 组已全部 16/16 成功、完整性通过。本工具八组 648 项独立核对通过；GuideLLM 八组的 128 条原生请求记录均明确 ignore_eos=false，正文集合完全匹配。实测随机输入 8529、GSM8K 输入 1212，各组输出均为 2048，不以预算值补写。

vLLM 16 组也已结束：原冻结分类 13 passed / 2 failed / 1 indeterminate。本工具八组全部通过、648 项独立核对通过；GuideLLM 五组完整，三组只有 15/16 收口，保存的 125 条实际原生请求记录均为 ignore_eos=false / continuous_usage_stats=true，不能补成 128 条。原 indeterminate 行因 1 ULP 浮点尾差解析失败；离线修复派生后为 13 passed / 3 failed，原 native、错误、报告及初始分类均不覆盖。[32 组独立明细、原值与窗口](natural_eos_control_results.md)。

## Normalization、Observation 与缓存

43 个 Normalization 均使用真实来源归档，逐项执行准备与真实验证；原始 TerminalBench 在准备阶段失败，修复后另行真实复验，AgentX 完整图上下文不适配时仅追加明确标记的根请求诊断。完整来源、选择规则和状态见 [Normalization 逐项结果](normalization_results.md)。SGLang 原始轮次为 37 成功、5 失败、1 超出上下文；TerminalBench 和 Responses 的两项修复另行真实复验通过，当前最新证据为 39 项所选请求成功、3 项服务能力/模板拒绝、1 项完整图超出上下文。该数字不是把不同轮次包装为一次 43/43 通过。

SGLang 生成部署未配置 embedding / rerank 对应任务，原始请求为 HTTP 400，但具体错误正文未保留，不能据此确定更细的上游错误分类；含中间 system 的原始消息被 Qwen 模板拒绝。AgentX 原始完整图峰值上下文 149837 / 252709，超过本次 32768 服务上限；根请求和专门选择的安全短链成功不代表完整图通过。

Observation 在真实 45 秒 Run 中取得客户端、SGLang 服务和 DCGM GPU 监控数据：15 个实时 monitor 快照中三组同时 available，2 个服务字段和 3 个 GPU 字段均有采样，Run 结束后 discovery 清理完成；各抓取时钟并非严格同步。GPU 利用率、显存和功率来自实际 DCGM，不用 `nvidia-smi` 输出伪装。WSL 不支持本次 DCGM DCP profiling，基础三字段通过。此测试验证链路可用，未验证监控零开销。[监控验证](observation.md)。

缓存验证关闭其他推理流量，重启 SGLang 开启缓存，确认空闲后重置缓存。每种协议 3 种 isolation × 2 种 scope × 2 Trial × 4 请求，共 48 请求；Chat 和 Responses 独立留档。[SGLang 缓存结果](cache_sglang_results.md)。

- Chat：正对照及同 scope 后续请求可见命中，但冷请求和跨 scope 的 cached_tokens 缺失；六组严格判定均为 indeterminate，缺失绝不记零。
- Responses：48 请求成功且 cached usage 完整。none 的 Trial 1 为 `[0,2048,2048,2048]`、Trial 2 全为 2048；跨 cycle 的 salt 与 first_turn_prefix 每请求均为零。相同 cycle 模式下，每个 Trial 的 salt 为 `[0,2048,2048,2048]`、prefix 为 `[0,2112,2112,2112]`，新 Trial 首条再次为零。证明当前部署、负载和协议下 scope 生效，相同 scope 内复用是设计行为。
- first_turn_prefix 改变真实输入文本和 token 数；不能把它当作所有后端上绝无缓存命中的普遍保证。Chat 的未知也不能用 Responses 的零替代。
- 显式启用的 SGLang 真实 E2E gate 通过 1 项。

## vLLM

初始同模型服务在加载权重前因 V2 runner 的 UVA 初始化失败，原容器与日志已保留。这不是 OOM。镜像提供 WSL2 pinned-memory 显式开关；当前内核 `5.15.146.1-microsoft-standard-WSL2` 的真实 UvaBuffer 小测试完成 CPU pinned→GPU 映射并读回正确值 28，随后只增加 `VLLM_WSL2_ENABLE_PIN_MEMORY=1` 重新部署，保持其他参数不变。[启动诊断与来源](vllm_uva_findings.md)。

加入该开关后保持 V2 runner，真实服务 smoke 通过：`/v1/models`、`/health`、`/metrics` 均为 HTTP 200，流式与非流式 Chat 均成功，usage 各为输入 20 / 输出 3 / 总量 23，结束原因为 stop。当前 cache-off 容器 `1ee21e7fa6b3`；完整部署参数留档于 `.scratch/real-serving-2026-10-28/remote/20261027T190824830007.json`。

vLLM 镜像实际 Transformers 5.16.1 / tokenizers 0.23.2 的离线诊断同样观察到旧 regex 与 8529 总输入估算；首个正式随机 C1 组的服务 usage 已确认输入 8529、输出 2048，与该版本分词预测一致。本工具该组 16/16 成功，81 项整数时间戳与正式 Trial 指标核对通过。

43 项 Normalization 单轮完成：38 passed、4 failed、1 unsupported_context。embedding / rerank 为 HTTP 404，openai-messages 为 HTTP 400；Responses 在 HTTP 200 后返回本工具 ProtocolError，原始该 Run 未保留 terminal 原因与 usage，不回填后续数据。后续独立探针、最小修复及新正式复验已完成，见下文；不能用 SGLang 成功结果替代此失败。AgentX 根请求诊断成功仍不代表完整图通过。原始结果：`.scratch/real-serving-2026-10-28/normalization-vllm-v13-ready/real-inference-results.json`。

原七工具矩阵 56 组已全部结束：56 个原生进程完成，46 组完整性 passed、8 组 SGLang 输入统计 indeterminate、2 组 GuideLLM GSM8K C1 的 15/16 failed。本工具八组全部成功，648 项整数事实到正式 Trial 指标的独立核对通过；GuideLLM 八组另均为输出策略 non-equivalent。[56 组独立明细](vllm_seven_tool_results.md)。两引擎修正 EOS 后的固定补充、缓存和缓存阶段真实 E2E 均已完成，详见前后专题。

vLLM Observation 唯一 45 秒 Run `run-c640b25b6c5d` 通过：15 个实时快照中 client / service / GPU 均 available，2 个原生 vllm 冒号服务指标、3 个 GPU 字段均实测采样，discovery 清理完成。结束后 metrics HTTP200 且 running/waiting 均为零；没有把监控通过解释成无性能开销。

vLLM AgentX 的固定八组已完成，无追加轮次。有限链双方两次均 6/6 成功、输入 88876 / 输出 552，实际请求内容、顺序和 usage 相同，HTTP 峰值并发均为 1。Replay 每轮官方 4 success + 1 cancel、输出 293；本工具 8 success、输出 602。两方抽样与截止/drain 策略不同，原生窗口也分别约 20.005 s 与 23.76–23.95 s，不能用不同人口和窗口宣称吞吐收益。[vLLM AgentX 逐项分析](agentx_vllm_findings.md)。

vLLM 缓存阶段每协议固定 6 Run / 12 Trial / 48 Attempt / 48 Turn。Chat 48 请求全部成功：none 的 Trial1=`[0,1584,1584,1584]`、Trial2 全1584；跨 cycle 的 salt、first_turn_prefix 两 Trial 均全零；同 cycle 的 salt 每 Trial=`[0,1584,1584,1584]`，prefix 每 Trial=`[0,2112,2112,2112]`。有 none 正命中对照，当前部署/负载下隔离、同 scope 复用和跨 Trial 边界均有观测。prefix 改变输入，跨后端命中块大小也不同，不能据1584/2048/2112给缓存效率排名。

Chat 阶段有一处验证流程失误：执行前部署 ID 绑定未完成，原始 manifest/Run/报告保留 `PENDING_ROOT_CACHE_ON_GO`。未重跑或改写；独立 `deployment-attestation.json` 用实际 b541 容器创建/inspect、独占执行窗口及158个原产物哈希作事后证明。这是 provenance 限制，应与缓存计数观测一并阅读。

Responses 48 请求均 HTTP200 后严格 ProtocolError，新修复保留了有效 usage/cached事实；其6个缓存 case 仍全部 indeterminate（transport failed），不能写成功。缓存数组虽有独立观测，不替代协议成功条件。已有真实 E2E gate 只执行一次：**1 passed / 4.87s**，1 warmup + 1 formal。缓存窗口收尾 running/waiting 均为零。[缓存与 provenance 明细](cache_vllm_results.md)。

常规最终服务已恢复并通过 health、models、metrics、流式与非流式推理：容器 `980879a408a0a0fd7c466bbab7fb3424fb7e9d7b04d7f76e7bc14488727b31e1`，同一 vLLM 镜像/模型/32k/8seq/0.80GPU，保留 WSL pinned memory、prefix cache 及 prompt token details；`VLLM_SERVER_DEV_MODE=0`，实际 OpenAPI 已确认无 `/reset_prefix_cache`、保留 `/metrics`、`/health`、`/v1/models`。DCGM 9400 服务运行。证据：`vllm-final-service-probe` 及 remote/20261027T212121378646.json、20261027T212122214393.json。服务入口：[模型列表](http://100.113.93.11:30000/v1/models)、[服务指标](http://100.113.93.11:30000/metrics)。

中点 28/56 组的原生完整性为 23 passed、4 个 SGLang 输入统计 indeterminate、1 个 GuideLLM failed。随机 C4 首轮中本工具有一条正常 `stop` 于 104 输出 token，全组输出 2024；vLLM bench / AIPerf / SGLang bench 同组也为 2024，GuideLLM 为 2048。已从实际原生 `request_args` 确认 GuideLLM 的 `ignore_eos=true`，由 `output_tokens_count=128` 的原生 formatter 加入；本次适配器只覆盖 thinking，漏掉 EOS 策略，属于我们的对照配置缺陷。其所有原始组均单列输出策略不等价，不能把实际输出补到上限后比较。矩阵结束后使用原生 extras 明确覆盖 false，并在两个引擎各做固定 AB/BA 补充；保留全部原始失败与不等价值。

已发现 GuideLLM 首轮 GSM8K C1 进程 exit 0，但原生报告仅 15/16 收口，`processing_requests=1`，正式输入 1106 / 输出 1920；该组判为测量失败，不补成 16。该时段服务日志有 16 条 HTTP 200 流启动记录，启动记录不证明完整收取。只读源码显示 shutdown 可能先于末条结果入队的竞态候选，尚无运行时线程轨迹定案。两台机器一次时钟读取相差约 5.53 s，因此日志关联不依赖未经校准的跨机绝对时间作为请求延迟。[GuideLLM 收尾审查](guidellm_final_update_review.md)。

唯一同输入 Responses 定向诊断已完成：`response.completed` 事件包含 `status=incomplete`、`reason=max_output_tokens`，error 字段缺失（不能当作显式 null）；usage 为输入 75 / 输出 32 / 总量 107、cached 0、reasoning 32，HTTP 200 后正常 EOF。严格 ProtocolError 判断有依据；本工具此前丢掉已解析的有效 usage 和原因，属于失败事实保留缺陷。窄修复通过针对性及全套检查后，只做一次新正式复验 `run-c7f206df8beb`：仍 failed / ProtocolError，Attempt 与 Turn 均保存 usage75/32/107/cached0、incomplete/max_output_tokens、errorMissingNone，SQLiteResultReader 与 ArchiveReader 逐值一致；32 个 non_text 事件及原始 ns 顺序保留。成功 cohort 仍为空，均值 unavailable/no_samples，成功 token 总量为数学定义的零，未把失败 usage 算成功。未增加兼容放行或测量版本，也未回填旧 Run。证据：`.scratch/real-serving-2026-10-28/vllm-responses-facts-v13-postfix/postfix-regression-evidence.json`。[诊断与修复边界](responses_vllm_review.md)。

实际镜像 18/18 选定源文件及 envs.py 已核对官方 0.29.0 commit 哈希；Chat 服务默认 `ignore_eos=False`、`min_tokens=0`，因此 AISBench / AIPerf 未发送这些字段属于本服务的自然 EOS 策略。GuideLLM 适配器已用原生 extras 明确覆盖 false，32 条真实原生构造器离线核验仅该字段改变，两引擎实际补充及原生请求核查均已完成。

## 修复验证与边界

前四处产品修复的首次冻结验收：`uv lock --check` 通过；pytest **2954 passed、50 skipped、2 deselected、0 warning**；Executor 原覆盖配置下综合语句/分支覆盖率 **95.42%**；Rust debug / release 各 **70 passed**，fmt、clippy `-D warnings` 通过。证据：`.scratch/real-serving-2026-10-28/product-fix-validation.json`。

新增失败事实保留修复的 native SHA 为 `6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72`。新增实际形状 Rust 1 项、native 桥接 7 个 case 先红；修复后 Rust 11 项及 native/指标 31 项通过。该 Responses 修复阶段冻结验收为：pytest **2961 passed、50 skipped、2 deselected、0 warning**，Executor 综合覆盖率 **95.42%**，Rust debug / release 各 **72 passed**，fmt、clippy、lock 全通过；464 个源文件及 native 哈希前后不变。该阶段证据：`.scratch/real-serving-2026-10-28/responses-fact-preserve-validation/validation.json`。

随后加入 ULP 计数解析的25个 collected case，相关33项检查通过。普通全套 `-W error` 完整保留为 **1 failed、2985 passed、50 skipped、2 deselected**（810.45s），错误为 HF CSV wrapper 新建二进制文件未持有/关闭，分配栈在 `datasets.xpandas_read_csv → xopen`，发生在本项目 load_dataset 返回前；一次 focused tracemalloc 检查再次复现。检查时官方修复 [684c57e / #8786](https://github.com/huggingface/datasets/commit/684c57edeea9d2f5ecbebfbbe92455f38c94e656) 尚未进入发布5.1.0，修复源码的 Hub 依赖与旧 Transformers4 约束冲突，后续按下段解决；没有修改我方关闭函数或忽略告警。原失败与处理分开留档：`final-repository-validation/full-pytest.xml`、`hf-csv-resource-diagnosis/diagnosis.json`、`hf-csv-dependency-audit/independent-review.json`。

隔离验证后，现已用标准 PEP508 直接声明官方 datasets 固定 Git SHA，适用于 pip/uv，未引入项目内 wrapper、vendor patch 或旧版 fallback。为满足维护中上游的依赖约束，声明 Transformers>=5.21,<6、tokenizers==0.23.3；锁定的14个版本/来源变化包另存证据。5.21 的 chat template 默认返回字典，两处调用显式 `return_dict=False` 保持现有 token-ID 列表合同。CSV focused tracemalloc 已转绿；现有 HFloader/tokenization/ServeGen 共31项检查无跳过、无 warning；32条冻结真实输入的新旧完整 token-ID/渲染文本/批量计数逐条相同（本地random8192、GSM1212，不改写旧服务8529）。主环境已同步、native仍6741，lock与依赖一致性检查通过。[上游修复与依赖范围](dependency-fixfinding.md)。

新环境第一次全量/cov完成为 **3 failed、2983 passed、50 skipped、2 deselected**，覆盖率 **95.42%**；三个失败都为测试写死旧类名 PreTrainedTokenizerFast，而新公开构造器真实类名为 TokenizersBackend，协议与Run事实检查已过。只把测试预期改为公共构造器 `.__name__`，不改生产元数据，3项定向全部转绿；随后普通全套 **2986 passed、50 skipped、2 deselected、0 warning**（544.24s，warnings-as-errors）。最终465源与native哈希无漂移，覆盖率仍引用同一生产源码测得的95.42%；51个Rust/构建文件逐一与72+72/fmt/clippy通过时对照无变化。lock及已安装依赖一致性检查通过。最终验收索引：`final-clean-validation/root-acceptance.json`，XML：`final-clean-validation/full-pytest.xml`，覆盖率JSON：`final-modern-hf-validation/executor-coverage.json`。所有失败轮次保留原XML。

最后按新依赖环境新增一次真实 E2E 复核。首个准备配置含不支持的 conditions.client_dependencies，预检0.33s失败、未发送推理，原配置/XML保留；仅删除该非法声明后在新目录执行，**1 passed / 4.81s**，1 warmup + 1 formal。它与缓存阶段的1 passed/4.87s是不同验收目的，未混成一次，也未重试失败请求。新配置和结果：`vllm-final-modern-hf-e2e-corrected/`。

所有真实推理性能记录均在上述依赖更新之前执行，其各自源、依赖版本和原生指标保持原样；这次最后的依赖修复不被用作新旧性能变化的因果证明。

核心物理行数 12211，超过 11000 软上限，相对 HEAD 增加 22；按仓库规则记录提示，不隐藏或以移动代码规避。此次未运行与任务无关的 C1000 实时校准，未声称严格客户端性能无回归。

本工具正式请求结果走 ResultReader / SQLite 可靠路径，其他工具保留各自原生报告；详细快照与派生报告单独留档，失败和未知值保留原状态。凭据不写入报告、配置或命令行。本项目本轮建议的 TypeSafe 机会限定在离线字段语义映射和证据分诊建议，详见 [两个有界机会与采用边界](typesafe_opportunities.md)；本次没有把模型判断加入协议解析、请求计时、token 事实或指标公式。

最终只读复核（2026-10-27 23:37 UTC）：模型列表、health、服务 metrics、GPU metrics 全部HTTP200，服务模型Qwen3.5-4B、上限32768。源变更未 commit/push。凭据字面量审查在记录时扫描3430个所选文本/配置/日志/SQLite产物、约418MB，未发现提供的SSH口令；范围与排除项见 `credential-literal-audit.json`，不将其冒充通用凭据或压缩Parquet扫描。
