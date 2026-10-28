# 真实推理验证，2026-10-28

状态：SGLang 各阶段完成，vLLM smoke 与 43 项 Normalization 已完成，七工具矩阵运行中；未完成项目保持 pending，失败不重跑至通过。当前结果见 RESULTS.md，下面保留各阶段决策记录。

- 顺序：SGLang → vLLM；每个引擎完成服务、七工具比较、43 项 normalization、observation 后再切换。
- 本地压测客户端通过 Tailscale 访问 Windows Docker GPU 服务。GPU 已确认 RTX 4070 Ti SUPER 16 GiB；桌面进程可能影响结果，属于真实功能与低并发对照，不是专用裸机性能验收。
- 七工具：perf-benchmark、vLLM bench、SGLang bench、EvalScope、AISBench、GuideLLM、AIPerf；沿用既有正式适配器并加入此前调研的 SGLang 官方客户端。
- 每工具每引擎：随机文本与 GSM8K 原始 question；每场景 16 请求、并发 1/4、两次独立重复，最大输出 128 token。随机正文目标 512 tokenizer token。共 56 组、896 正式请求/引擎；另记服务预热和官方 readiness 请求。增加 SGLang bench 的决定在任何正式负载发送前完成。
- 不合并 Trial，不以诊断值代替正式指标。逐工具记录计时窗口、TTFT、E2E、TPOT/ITL、实际 usage、失败和 unavailable。
- 随机与公共数据固定 seed/记录顺序，保留规范化输入和哈希；统一请求参数、推理开关与缓存策略，无法统一的差异明确披露。
- normalization 使用 repository/datasets 的真实源样本和四个新插件的已核实官方样本，共 43 项；保留 SOURCE.json；历史 preparation PASS 不能证明服务支持。分别记录准备、HTTP、最终 Turn 与能力限制。
- observation 验证实际 Run → discovery → GPU/engine scrape → Prometheus → monitor API，保留 run_id、源时间、available/reason。平台不支持的 GPU 字段不得补零或伪造。
- 用户新增缓存验证：在两个引擎分别显式开启真实 prefix cache 后，比较 none/salt/first_turn_prefix；通过同源 Attempt cached-token facts 和服务 counters 验证跨 cycle/Trial 隔离，以及同一 cycle/重放树保留共享的作用域。不凭 TTFT 变化声称成功。
- 用户新增 AgentX 对比：优先与 GuideLLM/AISBench/EvalScope/AgentX 定位本工具 bug。AgentX 复用官方 v1.0.7 原始 harness 与可装入 32k 的真实因果前缀，保留原请求、时间与依赖；短对照单列，不冒充 900 秒官方 submission，不截断正文或改 token 长度。
- 凭据仅通过隐藏输入进入 SSH 进程内存，不写配置、命令行、报告。
- 原始运行产物放 ignored .scratch/real-serving-2026-10-28，报告与复现入口在本目录；不 commit/push。

已发现：原 SGLang 容器退出（255）；本地 tokenizer.json 与远端一致，但 tokenizer_config.json 和 chat_template.jinja 不同，正式运行前复制远端原件并校验。Git 直连 DNS 故障后，经已解析 GitHub 地址成功完成 fast-forward pull：72fe85dd → f62b0a8f。新增四项 normalization，验证目录以最新 registry 为准。

已完成：SGLang 实际推理和 usage smoke；43 项首轮真实 normalization；TerminalBench 过滤顺序 bug 定向修复与补验；GPU exporter basic telemetry；Alloy 指标名协商 bug 的真实前后对照及正式配置修复。首轮全量 pytest 4 个过时 catalog 断言失败，修正后复跑 2929 passed / 50 skipped / 2 deselected；TerminalBench 相关 250 项严格 warning 测试通过。

SGLang 七工具 56 组已完成：55 个进程完成、首 AIS 随机 C1 操作取消；47 个 measurement passed、8 个官方 SGLang 原生输入统计与 usage 不一致为 indeterminate、1 个取消为 indeterminate。本工具全部 8 组 16/16 成功、648 项独立公式检查通过，原始结果在 benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools。

SGLang 完整 Observation 已通过，run-2809493ebe78，15 次 client/service/gpu 同时 available，discovery 已移除；第一次 preflight 因新验证脚本误用 aiohttp read(n) 读半个响应而失败且 load_sent=false，修复后的唯一实际 45s Run 在 observation-sglang-http-read-fix。此验证不证明性能无开销。

Tokenizer 差异已精确复现为服务 Transformers5.12.1 的 Qwen2Tokenizer 重建时丢失模型文件正则的 p{M}。同文件和 rendered 文本，服务/5.12.1 总量 8529，本地4.57.6及5.19/5.21为8192；只恢复正则即恢复全部IDs。最小例“แง่”，上游修复 PR49116。未改本工具生产依赖、原服务或正式结果。

当前 AgentX 在做同语料新对照，尚勿修改生产 Python/Rust 或重启。最初已运行 finite 四组、replay 首对，但实际官方 CLI 默认 coding，与本工具 Shakespeare 不同，故这些数据全部标非等价。已授权显式 prompts.mode=sonnet 的单变量实际 6 请求校验，成功后新冻结 finite AB/BA +20s replay AB/BA。安全主数据为 agentx-safe-chain-pair-ready（6请求、3根、3单链）；原31k边界和started54ms分支方案均未跑。

待 AgentX 释放后，Observation 子代理已准备两处最小产品修复（当前仍未应用）：全失败 cohort 平均token不应 available0；Responses 明确 max_output_tokens+error:null 合法终态不应混作缺terminal。新的一次真实 Responses 诊断已证实该合法终态，旧两条仅有incomplete原始事实仍不回填reason。方案3个scalar保留响应原因/错误是否报告/code，artifact schema22不变、measurement v12→v13，旧版立即拒绝、无migration；旧exports+13个源+4个native binary已哈希留档 pre-fix-v12-preservation。此项随后需覆盖率>=90和cargo debug/release/fmt/clippy。

剩余顺序：

1. 完成 SGLang 冻结的七工具矩阵；首轮 AISBench C1 无请求级 timeout，服务结束后客户端长期等待，操作级取消；C4 后续完整成功，不泛化为平台失败。所有后续操作级取消须满足服务无 active/queue 且原生记录/POST/RECV 至少 90 秒无进展。
2. 同源 facts 独立校验本工具公式，定位本地 tokenizer 模板目标 8192 与服务 usage 8529 的差异；不能把估算当真实输入。
3. SGLang Observation 45 秒完整链路；AgentX 有限真实前缀 AB/BA 与短 replay phase 对照，保持 cache off 和相同消息。
4. SGLang 重新部署开启 radix cache 和实际支持的 cache report，验证 none/salt/first_turn_prefix（3mode×2scope×2Trial×4请求）。none 无正命中或 cached usage 缺失时不宣称隔离成功。
5. 停止本任务的 SGLang 容器，按 launch_vllm.ps1 使用已有固定镜像部署 vLLM 0.29.0（cache off、相同 32k/8seq/0.80GPU）。DCGM 保留。
6. vLLM 服务 smoke、含 TerminalBench 修复 source hash 的 43 项真实 normalization、同冻结输入和参数的七工具矩阵。
7. vLLM Observation 和 AgentX 同源对照，随后单独 cache-on 重启及缓存验证，最终保留健康 vLLM 服务。
8. 汇总原始结果与逐项 bug 归因，完成变更后的全量项目检查、artifact/credential 审核，不 commit/push。

## 19:20 UTC 当前进展与后续依赖

- SGLang 上述项目均完成，详见 RESULTS.md 及各专题。四处产品修复已冻结；2954 pytest / 95.42% Executor coverage / Rust 70+70、fmt、clippy 全通过，source-freeze-v13.json 的 464 文件无变化。
- vLLM 初始 V2 UVA 错误保留；WSL pin-memory=1 真实 GPU 小探针通过后，只加该 env 的部署 `1ee21e7fa6b3` smoke 通过。当前 cache off。旧失败 probe 已结束，不会混入后续请求。
- vLLM Normalization 单轮 38/4/1；Responses ProtocolError 尚未定性。唯一同请求 probe 已 prepare 于 `.scratch/real-serving-2026-10-28/responses-vllm-terminal-probe-once`，cap32/请求 hash 固定；**矩阵结束前不得 POST**。见 responses_vllm_review.md。
- 七工具矩阵独占服务，tool_comparison agent 持有 session 90486，输出 `benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13`，已完成随机 C1 并进入 C4。禁止并行推理、生产源修改或重型测试。AIS 终止判据采用实际 vllm running/waiting 两 gauge，缺失不算零。
- 矩阵结束后：只读抓取 vLLM 实际镜像选定源码（vllm_source_snapshot.py）并核对官方 tag hash；一次 Responses 同输入 terminal probe；Observation45s；AgentX 有限和 replay AB/BA；然后 cache-on restart。
- cache-on 除 prefix flag 外，需要核实 `--enable-prompt-tokens-details`（默认 false 导致 Chat cached usage 缺失）和 `VLLM_SERVER_DEV_MODE=1`（官方 reset 路由开关）。Qwen3.5 hybrid 默认自动 align，不加 all。实际镜像核实后再改 launch_vllm_cache_on.ps1；保留 WSL pin env。
- 若单 probe 证实当前 decoder 在 event/status 矛盾时丢弃已解析有效 usage，单独修事实保留，仍维持 ProtocolError，禁止兼容放行。此实现修复不改 v13 公式/成功人口；需重新构建并做仓库要求的测试。可在 cache-on 冷启动期间做重型检查，避免与正式计时负载重叠。

## 19:44 UTC 追加发现与当前顺序

- 原 vLLM 56 组全部完成、窗口释放：46 native integrity passed、8 SGLang input indeterminate、2 GuideLLM GSM8K/C1 15/16 failed。ours 八组 648 checks 全过。SGLang/VL 原始 GuideLLM 实际 request_args 均 ignore_eos=true，故另列 comparability non-equivalent；这是本项目对照 adapter 漏覆盖，不能说原自然 EOS 策略等价。
- 固定补充计划 natural_eos_supplement_plan.json：两个引擎各 16 组（四场景 × R1/R2 × ours/GuideLLM AB/BA），共 32 组 / 512 测量请求；只修 extras.body.ignore_eos=false。原生构造器 32 条已验证只有该字段改变，adapter 8 个相关轻测试通过。原矩阵结束后才改 adapter，不改历史 native reports。
- AIS 15 case 的原生方法级 240 payload 无 min/ignore；AIPerf SGLang 8 case 的 128 真实 payload 也无强制输出字段，输入 multiset 完整；vLLM/SGLang native 明确 ignore EOS false。不能把离线 method payload 当实测 HTTP。实际 vLLM Chat protocol 默认 ignore_eos=false/min_tokens0 已查源码。
- 实际 vLLM 镜像 18/18 选定源码 SHA 全匹配官方 tag，证据 remote/20261027T194239938209.json + vllm-image-source-verified/comparison.json。
- 唯一 Responses probe 完成于 responses-vllm-terminal-probe-once/terminal-diagnostic.json：type 与 SSE name 均 response.completed，status incomplete/max_output_tokens，error 字段缺失，usage75/32/107 cached0 reasoning32，正常EOF。严拒 ProtocolError 有据；我们的 typed terminal facts 丢弃已确认，窄修复已授权但尚未改源（等固定对照结束）。不把外部probe数值回填原Run。
- observation agent 正在唯一 vLLM45s Observation。接着 normalization agent 跑 vLLM AgentX8组（同safe-chain/sonnet）；然后 root 停当前 VL、启动保留的 perf-validation-sglang-cache-off，smoke 后 tool agent 跑 SG natural-EOS16组；再停SG启动保留的同一VL cache-off，smoke后跑VL natural-EOS16组。
- 上述固定计时组结束后才由 normalization agent 实施 failed-facts helper+测试、重建native；root同时cache-on重启（脚本已加prompt details和DEV reset），让重型完整检查与冷启动重叠，不与正式负载重叠。随后 cache chat/responses各48与真实gate一次、最终健康服务、完整报告/审查。剩余不跳过，也不重跑到通过。

19:52 UTC 执行窗口调整：AgentX8组已结束（有限双方每次6/6、88876/552、actualpayload守卫均过）。已停VL并启动保留SG cache-off，service probe session54627在等待冷启动。为用好此空闲期，root明确撤销此前factfix延后hold，现由normalization agent实施窄fix/tests/native rebuild，observation agent独立review并在freeze后协调全部要求检查；不启动SG补充计时直到新native/源冻结且检查完成。之后两个补充引擎均使用同一修复后源码，后续cache阶段不再改生产。tool agent已收到hold，无未授权额外推理。

20:16 UTC 新冻结验收全部结束并释放：pytest exit0，2961passed/50skipped/2deselected/0warning，Executor95.42%，Rust debug/release各72、fmt/clippy、uvlock全通过；464源SHA和native6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72不变，证据 responses-fact-preserve-validation/validation.json。source-natural-eos-facts-v13.patch SHA706dc6d840c15d5990a4d3bad991d374820d68a5d331968687d27c8425d7fa9f。SG正式16补充已GO，tool session39133，输出sglang-natural-eos-control-v13；首对16/16、8529/2048且GL实录false已过。当前不可并发HTTP或重检查。

SG service probe54627已结束，原status failed保留（第一次health503但models200、两次推理均PASS），后续只读health200证据remote/20261027T195852610073.json。OpenAPI实际Chat/Completion默认ignore_eosFalse/min0（195743034179），get_server_info实际disable_radixTrue/.8/32k/8seq/0.5.20（195743167132）。后续不把原probe改绿。

接下来的明确动作：SG16结束即停SG、docker start保留同一perf-validation-vllm（cacheOFF、pin1），待smoke后先让norm跑唯一新正式失败facts case（vllm-responses-facts-v13-postfix；normalization_matrix.py run --prepared该目录 --timeout600，再summarize），保持ProtocolError但核75/32/107/cached0/errorMissingNone，无HTTP直到VL回来；然后tool跑VL16 naturalEOS-control-v13。obs只prepare新cache chat48/responses48目录，当前prepared_only/load_sentFalse，不绑定旧cacheOFF ID；待root按launch_vllm_cache_on.ps1重启新cacheON并给actual ID才run。cache完+gate后用launch_vllm_final.ps1再建常规cacheON服务、DEV_MODE=0，保留实验容器，最终health/models/metrics及OpenAPI无reset路由核实。整个期间不得commit/push。
