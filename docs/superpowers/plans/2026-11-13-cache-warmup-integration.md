# Cache warmup 集成审查与实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有 Trial preparation 中增加可选缓存预热，覆盖现有生成类数据集的首轮完整请求，以及单轮原始 token-ID 的精确前缀；保持请求事实、缓存作用域和测量窗口可追溯。

**Architecture:** 保留八 Stage。应用层决定预热对象并管理准备流程，PreparedCorpus 提供已经选择的数据，Executor 负责协议与缓存身份。服务预热、缓存预热、AgentX 内部 warmup 分别保留语义；缓存预热完成后才采正式 counters 基线、打开正式执行。

**Tech Stack:** 现有 Python/asyncio、immutable AttemptInput、BlobStore/mmap、Rust HTTP Executor、SQLite/Parquet、ResultReader、React；不增加依赖。

**Spec:** 本文第 1–7 节为设计与语义，第 8–10 节记录实施与验收。2026-11-13 已按授权实现并完成全部 26 项检查；最终全量回归 3769 passed、63 skipped、2 deselected，Executor 覆盖率 93.72%，无测试 warning。详见[实现与验收报告](2026-11-13-cache-warmup-delivery.md)；第 2 节保留实施前的代码审查基线。

**审查基线：** 当前 worktree HEAD `a4e2cb6b9329aca522c6a5126f046ff826ff840d`，日期 2026-11-13。本文所列行号对应该提交；实施前核对新分支差异。本次没有真实模型服务或多节点验收。

## Global Constraints

- 请求事实、测量准确性优先；不改变 TTFT/ITL/TPOT/E2E、正式 throughput、token accounting 和现有统计分母。
- 不新增 Stage、Scheduler 模式、后台 Hook 控制、用户可见结果数据库或正文日志。
- 正式 Session 内 Turn 顺序、recorded/live 历史、retry、cycle、图重放与 Trial 隔离保持原语义。
- 准备请求不进入普通正式 Attempt/Turn；AgentX 已有 warmup 事实与 profiling 窗口不改。
- 原始请求、生成响应、token-ID 数组、salt、鉴权和 per-record headers 不进入 metadata/SQLite/日志。
- 所有执行请求复用既有 Executor 的 prepare/execute/release 和取消资源管理；新能力不复制 HTTP 协议代码。
- 不建立持久索引，不下载大型数据，不重跑无关 C1000 校准；性能/真实缓存效果分别验收。
- 不引入弃用别名或旧行为 fallback；不修改现有数据格式以迫使用户重新生成数据。
- 已按后续授权实施；不自动 commit、push、merge。

## Review Focus

1. 相同文本但不同模板、system/tools、salt、租户或 DP rank：不得仅凭请求成功宣布命中或全节点已热（任务 2、5）。
2. 多轮 live 后续输入、recorded 未来历史、AgentX t* primer：不得提前发送未来 Turn 或注入预热响应（任务 2、5）。
3. 选择/排序/limit、有限 session_count、cycle 重放：不能从新 ordinal 猜前缀组或声称所有 cycle 覆盖（任务 2、3）。
4. 前缀预算冲突、输入截断、每记录 headers、原始 payload 已 seal：不能改变正式输入、错误去重或跨 BlobStore 读取（任务 3）。
5. 部分失败、取消发生在 release/close/scrape、配置目标掉线：必须保留部分准备事实，阻止错误正式启动，不把观测失败等同请求失败（任务 1、4、5）。

## 1. 结论与需要修正的认识

**可以合入现有 warm up 生命周期，但不是增加一个次数开关就完成。** 推荐两种明确的输入来源，共享同一缓存预热执行流程：

| 来源 | 发送内容 | 适用范围 | 不能承诺的事情 |
|---|---|---|---|
| `first_turns` | 选择后前 N 个 Session 的首个 Turn，保留完整输入、原输出预算和有效请求参数 | Chat、Completions、stateless Responses；普通单轮/多轮数据 | 不是 prefix-only；不会预热所有后续 Turn；成本受原输出预算影响 |
| `token_prefix` | 对符合条件的整数 prompt 取前 K 个 ID，按真实序列去重，每个不同前缀发送一次，输出预算 1 | 单 Turn、原始 ID、Completions | 不适用于任意 Chat 文本、源 hash 块或多模态 token 边界 |

新增能力只承诺“按所声明的输入与作用域执行了准备请求”。真实命中、驻留、跨节点覆盖仍由服务证据决定。第一版仅启用 `adapter: vllm`、`exclusive: true`、`cache_isolation: salt` 的受控组合；已有服务预热对 vLLM/SGLang 及 marker 的能力保持。

冷/热对照先复用 `experiment` 的两份 Run 配置，分别关闭/打开缓存预热。上轮讨论中“冷热用不同 Trial”属于可以进一步设计的组织方式，**当前 preparation 是 Run 级配置，不能已经按 Trial 切换**。此次不扩张 Scheduler 或 TrialPlan。

## 2. 当前调用链与关键代码证据

```text
Loader → Normalization → Selector → PreparedCorpus（sealed payloads + immutable plans）
    → 每个 Trial 冻结 EffectiveTrial、登记 Trial
    → ApplicationPreparation.prepare
        → ServicePreparation：检查 /v1/models，顺序执行前 N 个 Turn
        → prefix counters baseline
    → SessionStream / Metrics.open_trial / Executor runtime / Engine
    → trial.start → Scheduler 正式发压
    → drain / engine close → Metrics.finalize 抓 final counters → Saver / Exporter
```

| 证据位置 | 当前事实 | 对本计划的影响 |
|---|---|---|
| `app/preparation.py:36–45,77–118` | 服务准备强制独占与 salt/marker，沿 Session/Turn 发送前 N 个 Turn，维护独立 live history | 可以复用准备生命周期；不能把“前 N 个 Turn”当“每 Session 首轮” |
| `pipeline/preparation/streaming.py:553–569` | `warmup_sessions` 会截断最后一个 Session 并标记 `warmup=True` | 新 `first_turns` 不能直接使用此选择方式 |
| `runtime/http/request.py:163–165,196–211` | 同一 Executor 实例持有随机 HMAC key；缓存身份由 Trial、service/formal phase、cycle/replay_graph_id 决定 | 复用同一 Executor 实例；明确缓存域；仅复用 runtime 类型不够 |
| `pipeline/execution/trials.py:113–145` | preparation 完成后才打开正式 Metrics/Engine 并启动 Trial 时钟 | 新预热必须在此屏障前全部完成 |
| `app/preparation.py:137–150,177–199` | 默认单服务 baseline 位于 ServicePreparation 内；显式 targets 位于 ApplicationPreparation 内 | 两条 baseline 都必须移到全部准备完成后，避免其中一条包含缓存预热 |
| `pipeline/contracts/executor.py:24–38`、`pipeline/execution/engine.py:412` | `AttemptPlan.output_tokens` 的实际应用经过 Engine；service preparation 绕过 Engine | 不能只传 `AttemptPlan(output_tokens=1)` 就声称 wire 预算已改 |
| `plugins/executor/openai_responses/__init__.py:41–48` | Responses 预算来自协议参数，而不是 Turn.requested_output_tokens | `first_turns` 保留原预算，避免本任务顺带改全协议预算覆盖 |
| `plugins/metrics/standard/agentx.py:3–7,54` | AgentX warmup 留正式请求事实并进入通用统计；`agentx_profiling` 专门排除 | 不能笼统说“所有 warmup 都不进结果” |
| `plugins/metrics/standard/comparison.py:28–48` | 比较只从现有 preparation 解析 cache_state，尚无新预热策略 | 必须增加比较条件，不能将有/无缓存预热默认为同条件 |
| `integrations/prefix_cache_observation.py:224–235` | counters 是围绕正式流量的服务快照差分，没有逐请求或 measured_end 精确裁切 | 表达为服务观测窗口；独占声明不是逐请求归因证据 |

上述路径均相对于 `perf_benchmark/`。现有服务 warmup 会关闭自己的 runtime，正式阶段另开 runtime，因此它也不保证正式 HTTP 连接池已经被预热。

## 3. 已有数据集是否支持

“格式与执行支持”与“本机已有完整数据/模型”分开判断。当前 worktree 有 `examples/data` 的小 fixture 和 corpus recipes；`repository` 没有实际下载的数据/tokenizer，recipes 仍需配置目标模型。不能将插件存在等同真实数据已就绪。

| 数据/表示 | 当前服务 warmup | 本计划 `first_turns` | 本计划精确 `token_prefix` |
|---|---|---|---|
| `tokenid + tokenize_prompt:true` | 数据可执行，但现有示例 `cache_isolation:none` 与 service preparation 配置冲突 | 支持，改为受控 salt 配置 | **直接作为首版核心支持**；显式 K，无须重建已有 Parquet |
| 文本 `tokenid`、random/seed/profile 生成的 Chat | 支持匹配 Executor 的请求 | 支持完整首轮 | 不支持直接按 sampled ID 长度裁文本 |
| GSM8K、SWE-Bench 等普通单轮 Chat | 支持 | 支持；本身不一定存在有价值的公共前缀 | 无通用可验证边界，不自动推断 |
| ShareGPT recorded 多轮 | 顺序发送指定 Turn 数 | 仅每个选中 Session 首轮 | 后续 recorded 历史不做提前缓存 |
| ShareGPT live 多轮 | 顺序暖跑，维护自己的 live history | 仅确定的首轮输入；预热回答不进入正式历史 | 后续真实回答未知，不支持预构造 |
| OpenAI messages / Mooncake HF 多轮 snapshot | 支持完整 recorded snapshot | 支持首个选中 snapshot；其中可能已包含较长历史 | 不把 messages/字符串公共段当精确 token 前缀 |
| 文本/工具 stateless Responses | 支持原执行路径 | 支持完整首轮、原预算 | 不支持；不能偷换到 Completions 协议 |
| Mooncake FAST'25 / Bailian prepared trace | 支持其已有合法执行路径 | 仅非 causal 普通 Session 且与匹配 Executor 兼容时支持 | 来源 hash 块未贯通运行时前缀契约，不直接支持 |
| AgentX causal / agentx-replay | 已有独立 service warmup 与图内 warmup 语义 | **新模式首版拒绝 causal 输入/graph replay** | 同左；不替代 t* primer |
| AgentX timeline 非 causal snapshot | 可走普通 snapshot 执行 | 按非 causal Chat snapshot 支持完整首轮 | 不把来源 hash 当作 token 边界 |
| ServeGen hashed-conversations、TraceLab | 可以预热重建/占位后的实际输入 | 普通非 causal 数据可预热其实际首轮；必须保留近似标签 | 来源 hash 或 cache 计数不是可发送前缀，不支持 |
| 多模态 Chat / 已支持的多模态 snapshot | 匹配现有协议时可执行完整请求 | 可复用完整首轮请求；媒体内容/服务处理未验证，不承诺 token exactness | 不支持视觉、音频或视频 token 前缀 |
| Embedding / Rerank | 原有服务准备路径保持 | 新缓存预热模式拒绝：不是此次自回归 KV cache 语义 | 不支持 |

关键依据：

- `corpus/synthetic.py:197–207,271–286` 的原始 ID 路径只有单轮，内容是 `prefix_ids + suffix_ids`；`plugins/normalization/tokenize_prompt/__init__.py:43–59` 保留整数 prompt。当前产物没有逐行前缀 group metadata。
- `corpus/synthetic.py:238–246,296–312` 的文本路径先 decode 再构造 Chat；`shared_prefix_tokens` 是采样 ID 长度，manifest 的 exactness 为 false。配置了 block_size 也不能证明最终 Chat token 块对齐。
- `plugins/normalization/sharegpt/__init__.py:59–85` 区分 recorded/live；`plugins/executor/openai_chat/content.py:7` 负责真正拼接历史。当前 user message 并不等于后续 Turn 的完整输入。
- `plugins/normalization/openai_messages/__init__.py:22–34,105–124` 的多轮是 snapshot 分组，显式不支持 live；`mooncake_hf/__init__.py:151–185` 提供完整 recorded 历史。
- `corpus/agentx_reconstruction.py:59,169–192,326–333` 的 hash 映射是 root-local，最后输出 Chat snapshot；源 `64 × hash LCP` 不等于服务端 Chat token offset。
- `corpus/trace_servegen.py:214–229` 明确 `prefix_blocks_known=False`；`plugins/normalization/tracelab/__init__.py:79–105` 发送 length-approximate 输入，历史 cache 字段只作为来源 metadata。
- `corpus/profile.py:38–93` 的 prefix digest 聚合没有 Turn 成员映射，不能直接用 `prefixes.parquet` 作为 warmup 清单。

## 4. 推荐配置与准确语义

以下配置已实现。已有 `warmup_requests` 继续表示服务预热 Turn 数，新增 `cache_warmup` 是独立可选项，不将旧字段换一个含义。

```yaml
application:
  preparation:
    adapter: vllm
    exclusive: true
    warmup_requests: 2      # 仍为独立服务预热；未写时沿用现有默认 1
    timeout_seconds: 60    # 服务检查 + 两种准备请求的总执行时限
    cache_warmup:
      source: first_turns
      sessions: 8          # 前 8 个合格 Session 各发送首 Turn；保留原输出预算
  prefix_cache:            # 仍只负责 metrics 观测，不是请求定向配置
    targets:
      - {name: worker-a, url: 'http://127.0.0.1:8001/metrics'}
      - {name: worker-b, url: 'http://127.0.0.1:8002/metrics'}
    timeout_seconds: 5
# pipeline.executor.settings.cache_isolation 必须为 salt
```

精确前缀来源替换为：

```yaml
cache_warmup:
  source: token_prefix
  tokens: 256             # 明确指线上请求中原始整数数组的前 256 个 ID
  max_requests: 1024      # 不同前缀的发送上限；超过后预检失败，不静默截取
```

规则固定如下：

1. `first_turns.sessions`、`token_prefix.tokens/max_requests` 必须显式给出正整数；拒绝 bool、未知字段及两个来源的混搭配置。不存在隐式 `all`、自动猜 K 或自动读取邻接 manifest。
2. 输入范围来自 Selector 之后的 PreparedCorpus。初始范围上限 `initial_count = min(corpus.session_count, stop.session_count)`；stop.session_count 未设置时取 corpus.session_count。向独立 `session_stream(on_exhausted='error')` 传这个有限 initial_count，不能直接传正式 cycle 的更大 stop count，也不能用无上限遍历。duration 不能预知哪些请求最终 admitted，摘要称“选定初始输入”，不冒充实际覆盖率。
3. `first_turns` 取每 Session 第一个选中 Turn；不是原始数据里全局最早 Turn，也不是整个 Session 的所有 Turn。不额外去重，保留每条请求自己的 headers 和输入上下文。
4. `token_prefix` 限普通单 Turn completion snapshot，正文仅包含非空非负整数 `prompt`；要求 `0 < K < len(prompt)`。完整 prompt 预热使用 `first_turns`，避免两种语义混用。
5. `token_prefix` 按实际截取出的 ID 序列去重，与排序后的 ordinal 或 recipe 组号无关。K 可从旧 manifest 人工填入；既不信任 manifest 是当前数据，也不要求产物加字段。
6. `token_prefix` 拒绝 per-record headers、非纯 prompt snapshot、输入截断/替换参数（如 `truncate_prompt_tokens`、`prompt_embeds`、`suffix`）、以及与输出预算 1 冲突的 `min_tokens > 1`。其他参数通过现有 Executor 校验。不能把旧 headers PayloadRef 误交给新临时 BlobStore。
7. 第一版新模式要求 vLLM、独占声明、salt。`none` 会造成跨 Trial 隔离缺失；marker 会改输入且不能隔离它之前的 system/template。新模式拒绝这两个组合；旧 service warmup 行为保留。
8. API key 采样、网关租户、LoRA/model 与 DP 路由可能决定服务缓存域。同一个客户端 salt 不证明所有这些域都命中；请求沿用原协议鉴权规则，不增加每租户或每 rank 预填充承诺。
9. 所有新计划静态校验与去重必须在 `/v1/models` 和任何准备 HTTP 请求之前完成；失败不留下部分预热流量。完成计划后，整个准备执行受统一 timeout 与 cancellation 管理。大型计划构造在线程中，分批检查取消，不阻塞事件循环。

## 5. 单轮、多轮及其他场景的行为

| 场景 | 计划行为与判定 |
|---|---|
| 普通单 Turn | 预热与对应正式请求共享 Trial、初始 cycle 0 的缓存域；正式请求仍从数据集起点执行 |
| 多 Turn recorded | 只预热首个选中输入；后续数据集回答由正式 Executor 按既有规则拼接，不提前加载未来历史 |
| 多 Turn live | 暖跑产生的回答立即释放；正式 Turn 2 只能使用正式 Turn 1 的回答。即使两次回答不同，也不能把暖跑答案替换进去 |
| 多 Turn snapshot | 首个选中 snapshot 可能已含来源历史，按它实际输入预热；不宣称它是原始会话第一问 |
| retry | 同一正式输入/作用域保持原缓存身份；重试本身可能增加缓存热度，事实继续记录 |
| on_exhausted=cycle | 只准备 cycle 0；后续 cycle 继续换盐，摘要明确 `initial_cycle_only`，不追加后台补热 |
| sweep/repetition | 每个 Trial 重新计划并准备本 Trial 的初始域；盐不同不代表旧 Trial 的 KV 容量已经释放 |
| open-loop / arrival ramp | 准备完成后才建立正式 offered 时钟；不把准备耗时计入 arrival lag、offering duration 或 admission |
| AgentX / trace-causal | 新模式首版预检拒绝 causal/graph 输入；原图内 warmup、1-token 额外配额、交接屏障、profiling cohort 不改 |
| 冷/热对照 | 两份 Run 配置复用同数据、负载与生成参数，仅 cache_warmup 策略变化；cold 指“无主动填充初始域”，不是全程零命中 |
| 缓存淘汰与并发竞争 | warm 指完成指定准备请求；不保证所有 prefix 持续驻留。大量组、长准备时间或其他负载可能使早期预热项被淘汰 |
| 多节点/DP | metrics targets 仅决定观测来源；不将 requests 重复次数或 targets 数冒充每组每 rank 覆盖。实际路由和驻留均保持未验证 |

不把“自然多轮逐步复用”与“提前缓存未来 recorded 输入”混在同一个实验。本轮不加入后者模式。

## 6. 接口、责任与资源设计

### 6.1 缓存域与执行目的分开

在 `pipeline/contracts/executor.py` 的 `AttemptInput` 增加 `cache_domain: Literal['formal', 'service_warmup'] = 'formal'`，`capture()` 增加同名 keyword 参数并验证值。

- 正式请求、AgentX 图内 warmup 仍是 `formal`；AgentX `AttemptPlan.phase` 保持原样。
- service preparation 显式传 `service_warmup`；新 cache preparation 显式传 `formal`，目标 scope 为 cycle 0。
- `HttpRequestPlugin._cache_identity` 由 typed cache_domain 决定原来的 warmup/formal 字段，Trial/cycle/replay_graph 和实例 key 算法不改。
- 删除通过 `Session.metadata.warmup` 推导缓存身份的实现。metadata 可以继续描述准备目的，但不再控制隔离。各协议的 `cache_phase` 请求事实使用同一规则，避免身份与事实不一致。
- 不改变原 Turn、EffectiveTrial 或正式 request_parameters。缓存预热使用独立 Session/Turn 身份与 immutable input clone；响应不回流正式 Session。

### 6.2 数据选择与协议变换

- 新 `app/cache_warmup.py` 拥有配置解析、初始输入选择、上限检查和准备摘要。复用 `PreparedCorpus.session_stream(..., on_exhausted='error')` 的独立遍历；不依赖 `_SessionPlan` 私有结构，不增加提前正文预取队列。
- `first_turns` 复用原 PayloadRef/headers/完整首轮输入；原输出预算保留。这使 Responses 不需要新增预算覆盖接口，也不改变自然/固定输出、工具、system prompt、模板参数约定。临时 Session 只保留该首 Turn，使 `is_final_turn=True`，避免无谓保留 live 回答；正式 plans 不变。
- `token_prefix` 的 JSON/整数 prompt 校验与序列截取由 Completions Executor 实现。给 `ExecutorPlugin` 增加窄方法 `build_cache_prefix(value: AttemptInput, trial: ExecutorTrial, token_count: int) -> bytes`；默认显式拒绝不支持，只有 Completions 实现。实现用 `settings_for_trial(trial)` 校验合并后的参数，覆盖原配置和 `trial.before_start` 的有效覆盖值；不能只检查 plugin.settings。应用层不拼协议正文、不导入具体插件。
- 该方法只生成 `{"prompt": [前 K 个 ID]}` 的暂存 payload，不发请求。公共准备方将不同前缀写入独立临时 BlobStore，seal 后以 `requested_output_tokens=1` 的新 completion input 发送；不 append 已 seal 的原 corpus，不复制原完整输入的 profile/token 数到缩短后的 input。
- 去重记录只保留有界摘要与 PayloadRef；必要比较读取已暂存前缀，不能把全语料正文常驻内存。上限超过时在发送前失败。构造线程收到取消后必须退出并完成交接，才能释放它仍使用的 store。执行侧释放顺序为 release settlement → session/runtime close → 临时 BlobStore close。
- 新契约、公共身份代码计入核心行数；应用层选择策略与具体协议实现按实际职责分类，不通过换目录规避核心软限制。

### 6.3 preparation 生命周期

```text
配置 + 已选输入预检（禁止网络副作用）
  → /v1/models
  → 原 service warmup（独立域，原历史规则）
  → cache warmup（正式初始域，无未来 Turn）
  → close preparation runtime / release 所有正文
  → 抓 formal baseline（显式多 targets 或默认单服务）
  → 正式 Metrics / Engine / Scheduler
```

首版两种准备复用现有顺序执行与清理机制；不复制一套 HTTP runner，不增加并发、重试或每 rank 路由策略。可以在同一 preparation runtime 内顺序执行两组 Session；始终复用正式阶段将使用的 Executor plugin 实例。后续[2026-11-14 证据与路由计划](2026-11-14-cache-warmup-evidence.md)已扩展显式目的地和有界并发，保留相同 Executor、缓存身份及清理边界；本段记录首版范围。

新计划失败、请求失败、取消或关闭失败均应保留已知准备计数，阻止正式请求启动。清理失败不能覆盖原始失败和部分事实。观测抓取失败仍只降低 availability，不把已成功的准备请求改成失败。

## 7. 结果、比较、展示与证据边界

### 小摘要，不新增准备期指标系统

在现有 `PreparationFact` 增加可选的 immutable `CacheWarmupFact`，字段固定为：

`status`、`source`、`selected_sessions`、`planned_requests`、`attempted_requests`、`succeeded_requests`、`prefix_tokens`（仅 token_prefix）、`target_scope='initial_cycle_0'`、`input_evidence`、`backend_verification='unverified'`、`failure_reason`。

- status 取 `completed/failed/cancelled/not_started`；仅配置关闭时整个 fact 为 None。启用后从计划阶段就建立摘要：服务准备先失败时 cache 部分为 not_started，缓存计划本身校验失败/取消则分别为 failed/cancelled；不能让比较器把未成功执行误读成关闭。计划构造未完成时 selected/planned 数量允许 None，不能用 0 伪装已知空计划。attempted/succeeded 为实际非负计数。
- `input_evidence` 取 `full_request_preserved` 或 `raw_token_prefix_preserved`，它们均为客户端输入事实，不是后端命中证明。
- attempted 表示进入执行尝试，不等于服务端已经收到。计数只累计实际发生的行为。
- 旧 `cache_state` 继续描述服务准备采用的隔离机制，不能复用为 cache_hot=true。
- 通过既有 Trial metadata → SQLite → Parquet summary → ResultReader 路径保存小摘要；不保存每组正文、IDs、salt、headers 或无限长成员清单。
- **首版不新增准备前 counters 抓取和准备期 TTFT/吞吐公式。** 它们不能证明每 prefix/rank 已热，当前目标无需扩展 `TrialPreparation` 返回类型或引入完整准备 diagnostics。

### 正式指标与比较

- 当前三项正式 prefix_cache 指标与 local/external diagnostics 继续使用准备之后的 baseline。基线必须在 service + cache 两类准备及 runtime 关闭之后。
- Run wall-clock 和 Stage 生命周期仍包括准备时间；普通正式请求窗口不包括。AgentX 原有通用统计与专用 profiling 边界保持。
- `comparison_conditions` 增加 `cache_warmup_policy`，由实际 preparation fact 派生 source、选择范围、K、scope 和完成情况；不得仅使用用户填写的 cache 标签。
- 对照可显式允许 `cache_warmup_policy` 变化，但后端隔离未知、数据来源未知、负载无效等仍保留 unknown/indeterminate，不能因为 allowed_changes 就宣称回归判定有效。
- 现有 synthetic manifest 的 theoretical rate 包含每组/DP 首次冷请求假设。开启主动缓存预热后标注该冷启动理论模型“不适用于本次初始条件”，不改旧 manifest、不将新实测命中替换成理论值。

### 需要同步的消费者

- `app/results/queries.py` 的 evidence、`frontend/src/PrefixCacheEvidence.tsx` / `pages/Run.tsx` / `labels.ts`：显示准备类型、对象数、实际完成数、初始 cycle、后端未验证；将 exporter target coverage 标为“观测目标覆盖”。
- `app/control_config.py`、`frontend/src/ControlPreview.tsx`：启动摘要使用安全字段白名单；新配置错误在应用执行入口一致拒绝，不在 UI 创建第二套校验语义。
- `plugins/exporter/shareable/report.py:536–569` 当前按含 warmup 的标量 key 判断，不能原样解释新嵌套 fact；console/html 的 preparation 展示也要同步验证。
- 不新增 SQL 表或并行结果文件；现有 metadata 容器不变，正式 measurement contract 不改。若实现中实际改变持久化 schema，按仓库要求升级并拒绝旧版本，不做 migration。

### 外部实现参考与限度

vLLM 官方说明 cache_salt 参与首块 hash，同盐才具备共享缓存的必要条件；这支持本计划复用正式 salt 的设计，但不能证明当前目标部署已启用、遵守隔离或 KV Connector 也采用同一域。[vLLM 官方 Prefix Caching 设计](https://docs.vllm.ai/en/stable/design/prefix_caching/)

前次 AISBench 对比已经确认的借鉴点是“先准备、后正式测量”；仅向共享推理 endpoint 重复发送请求仍不能证明每个 rank 覆盖。本计划继续保留该证据边界。

## 8. 实施任务与依赖

任务 1 → 任务 2；任务 1、2 → 任务 3；任务 2、3 → 任务 4 → 任务 5。每项先建立行为断言再实现，不以 parser 接受配置作为完成。

### 任务 1：显式缓存域，保持旧隔离与 AgentX 行为

**Modify:** `pipeline/contracts/executor.py`、`runtime/http/request.py`、`runtime/http/snapshot_http.py`、`plugins/executor/openai_chat/request.py`、`plugins/executor/openai_completions/__init__.py`、`app/preparation.py`。路径均相对于 `perf_benchmark/`。

**Interfaces:** `AttemptInput.cache_domain` 与 `capture(..., cache_domain=...)`；默认 formal，service preparation 显式指定隔离域。身份与 cache_phase 元数据保持一致。

- [x] 新增 `test_explicit_cache_domain_preserves_trial_cycle_graph_boundaries`：cache preparation 和正式 cycle 0 同盐；service、其他 Trial/cycle/graph 不同；retry 同盐；不存在以 metadata 冒充正式请求的路径。
- [x] 更新已有 salt/marker 测试使用显式 domain，并保留 AgentX warmup/profiling/branch 同域断言；先运行确认新输入契约尚不存在导致失败。
- [x] 实现 typed domain，移除旧 metadata 推断，遍历所有 cache_phase 生成点，不改变 HMAC 的其余输入或日志脱敏。
- [x] 运行 `uv run pytest tests/executor/test_cache_salt.py tests/executor/test_cache_marker.py tests/app/test_experiments.py tests/scheduler/test_agentx_warmup.py -q`；全部通过且无 warning。

### 任务 2：首轮完整请求缓存预热闭环

**Create:** `perf_benchmark/app/cache_warmup.py`、`tests/app/test_cache_warmup.py`。
**Modify:** `perf_benchmark/app/preparation.py`、`app/main.py`、`pipeline/contracts/preparation.py`、必要的 `pipeline/execution/trials.py` 失败事实交接，以及 `tests/pipeline/test_trial_preparation.py`。

**Interfaces:** `CacheWarmupSettings.parse(value)`；`CacheWarmupFact` 如第 7 节；`ServicePreparation` 接受可选 cache_warmup。输入选择使用已选 SessionStream 和冻结 EffectiveTrial；输出为原 PreparationFact + 小缓存预热摘要。

- [x] 添加配置拒绝、数量不足、finite stop.session_count、causal/graph/non-generation 拒绝测试；错误必须在任何 HTTP 之前发生。加入2个源Session、正式cycle到5个Session的用例：初始计划只遍历2个，不因使用on_exhausted=error误报；AgentX timeline非causal snapshot按普通输入处理。
- [x] 添加单 Turn、recorded/live/snapshot 多 Turn、Responses 原预算、工具/多模态完整输入、per-record headers 的行为测试。预热只发送每个选中 Session 的首 Turn，不改正式 payload/输出预算/模板和历史。
- [x] 添加 live 对照：暖跑与正式首轮故意返回不同回答，正式第二轮只能包含正式回答。验证准备历史在收尾释放。
- [x] 实现选择和顺序准备，沿用现有资源机制；保留 service warmup 前 N Turn 的旧含义。将两类 baseline 都安排在全部准备完成并关闭 runtime 后。
- [x] 运行 `uv run pytest tests/app/test_cache_warmup.py tests/app/test_experiments.py tests/pipeline/test_trial_preparation.py tests/e2e/test_prefix_cache_warmup.py -q`，确认首轮缓存预热有真实 mock HTTP 闭环。

### 任务 3：精确 token 前缀与现有产物直用

**Modify:** `perf_benchmark/pipeline/contracts/executor.py`、`plugins/executor/openai_completions/__init__.py`、`app/cache_warmup.py`。
**Test:** `tests/executor/test_openai_completions.py`、`tests/corpus/test_tokenize_prompt.py`、`tests/app/test_cache_warmup.py`。

**Interfaces:** `ExecutorPlugin.build_cache_prefix(value: AttemptInput, trial: ExecutorTrial, token_count: int) -> bytes`；Completions 实现 pure integer-prompt 变换并校验有效 Trial 参数，其他协议显式拒绝。临时 BlobStore 由准备方管理，正式 payload 与数据 artifact 格式不变。

- [x] 添加固定输入 oracle：三个 prompt 的前四个 ID 分别为 `[10,11,12,13]`、相同序列、`[20,21,22,23]`；K=4 必须只预热两个不同序列，保持 ID 顺序与数值，wire max_tokens=1。
- [x] 添加 selector 重排/过滤/limit 后的去重测试；旧 generated Parquet 不增加 metadata 也能通过。K<=0、K>=prompt长度、bool/非法ID、M不足、每记录headers、输入变换参数及min_tokens冲突全部预检拒绝；参数冲突分别来自 extra_body 和 trial.before_start，必须都在HTTP前拒绝。
- [x] 实现 Executor 变换与有界计划构造，不 decode/re-encode，不把 bytes/数组放 metadata；复用原请求参数校验，临时 input 的 1-token 预算不泄漏到正式请求。
- [x] 加入计划构造取消、临时 mmap 仍被持有、执行失败等清理测试，确认输出响应不保留。
- [x] 运行 `uv run pytest tests/executor/test_openai_completions.py tests/corpus/test_tokenize_prompt.py tests/app/test_cache_warmup.py -q`。

### 任务 4：失败事实、比较、归档与展示

**Modify:** `perf_benchmark/app/preparation.py`、`pipeline/execution/trials.py`、`plugins/metrics/standard/comparison.py`、`app/results/queries.py`、`app/control_config.py`、`plugins/exporter/shareable/report.py`、必要的 console/html render；第 7 节列出的 frontend 文件。

**Interfaces:** 所有消费者从 ResultReader/Trial preparation fact 派生，不另存事实；比较条件名固定为 `cache_warmup_policy`。

- [x] 测试 service 先失败/cache 尚未开始、service 成功/cache 第 2 项失败、执行取消、release settlement/close 抛错、baseline 取消：启用策略不丢失、部分计数正确，正式 Attempt/Turn=0，终态准确，资源 exactly-once 关闭且原始失败保留。
- [x] 验证 cache 预热后 baseline 的默认单服务与显式多 targets 两条分支；targets 503/reset/series mismatch 保持 unavailable/partial，不伪造命中。
- [x] 扩展 `tests/metrics/test_cross_run.py`：策略不同必须显式允许，unknown 后端验证不能被 allowed_changes 消除，混合 Trial 策略不能汇总成一个已验证状态。
- [x] 扩展 `tests/saver/test_reader_queries.py`、archive/result-service 测试：SQLite、Parquet、summary-only preparation 摘要一致；默认 trials 查询不额外读取大型 diagnostics。
- [x] 更新 UI/HTML/shareable/console 小摘要和配置参考；新增 warmup 类型、目标 scope 与未验证文案测试。维护 `docs/plugin-runtime.md`、`docs/experiments-and-control.md`、`docs/offline-workloads.md` 与 `examples/config-reference.yaml`。
- [x] 添加 `examples/corpus/cache-warmup-first-turns.yaml`、`cache-warmup-token-prefix.yaml` 及冷/热两 Run 的串行实验示例，明确原冷启动 theoretical rate 不适用。
- [x] 运行相关 app/metrics/saver/exporter/frontend 测试及生产构建；浏览器检查准备成功/失败、无观测、partial targets 的桌面和移动端展示。

### 任务 5：状态化 mock 验收与完整回归

**Create:** `tests/e2e/test_cache_warmup_integration.py`、`benchmarks/cache_warmup_mock.py`。
**Reuse:** `benchmarks/prefix_cache_multinode_mock.py` 保留其原采集故障测试，不将固定计数模型冒充缓存模型。

- [x] mock 从真实收到的 `(model, salt, rank, token prefix)` 建缓存；Chat/Responses 使用固定可解释的测试模板，Completions 用原始 ID。块大小固定 4；同 salt 同 rank 相同前缀可命中，换盐/换rank/变前缀自然 miss。计数由缓存状态派生，不预填命中率。
- [x] 构造 K=8、输入长度12的请求：准备8个ID后，正式请求在测试模型中恰有8个可复用输入token；其余4个不预热。改变前缀/namespace/路由得到预期miss。mock公式只代表测试模型，不是所有真实后端的断言。
- [x] 双 endpoint/多 rank：验证路由到未热 rank 会miss；观测目标2/2仍不能推出每prefix每rank已热。加入外部Connector缺失、reset、series变更、503、共享其他流量、淘汰场景。
- [x] 验证准备流量不进入普通正式请求数/token数/窗口；Run wall-clock包含准备；AgentX原指标不变。sweep/repetition每Trial重做；cycle1仍新域，不伪造全程warm。
- [x] 执行第 9 节完整门禁，保存全部结果；修复失败后只重跑受影响检查和必要全回归，不跑到性能偶然通过。

## 9. 验收矩阵与运行命令

| 验收面 | 数据构造/故障注入 | 观测点 | 通过标准 |
|---|---|---|---|
| 输入身份 | 原始IDs、固定模板、system/tools变化、source重排 | 收到的wire body、salt关系、不可变原payload | 请求来源和范围正确；只有计划允许的前缀/预算变化 |
| 单/多轮 | 两个Session各3Turn，recorded/live/snapshot，暖跑答案故意不同 | HTTP顺序、正式history、cache fact | 首轮only；正式下一轮不含暖跑答案；原历史语义不变 |
| 测量 | 2次service、2次cache、4次正式 | scrape时序、SQLite/Parquet、ResultReader | 正式4次及其token/window；baseline在4次准备后；准备摘要独立 |
| 初始范围 | session_count、duration、selector limit、cycle、重复Trial | 实际发送身份和summary | 只声称计划初始输入；新cycle/Trial遵守原隔离 |
| DP/故障 | rank路由偏斜、逐项失败、503/reset、淘汰、取消 | 真缓存mock、target diagnostics、终态与资源计数 | 无虚假热度/coverage；准备失败不发正式流量；已知事实保存 |
| 生命周期 | 超时/取消在prepare、execute、release、close、scrape | Runtime/session close次数、view/BlobStore释放 | 服从既有取消结算契约，每资源一次关闭；不新增无限等待 |
| 性能边界 | 多组长prefix、M上限、大语料扫描 | 准备耗时、RSS、event-loop heartbeat | 构造在线程、工作集有界；不增加正式收流/持久化热路径操作 |

实现完成后执行：

```bash
uv lock --check
uv run pytest
uv run pytest --cov --cov-config=tests/executor/coverage.ini
```

Executor Python 执行链语句与分支综合覆盖率至少90%，不能靠排除生产代码/错误分支达标。前端按现有 package scripts 运行全部测试与 production build。`tests/core/test_code_size.py` 报告公共代码增量及软限提示。

预计无需改 Rust；如果实现确实改了 native/request 生命周期，则额外在 `perf_benchmark/` 执行仓库要求的 debug/release cargo test、fmt、clippy。无收流热路径或并发机制变化不重跑无关 C1000 校准。

真实服务/数据具备后才启用 `PERF_BENCHMARK_REAL_E2E=1 uv run pytest`，并另行保留单节点及多节点 vLLM 的请求/指标对照。mock完成只能标为客户端功能验收；实际KV命中、驻留、DP预热覆盖及吞吐/延迟收益仍待真实环境验收。

## 10. 审查基线与明确不做的范围

实施前已读取主调用链并由三个独立检查分别核对数据集、Executor/多轮、测量/消费者。当时未修改生产代码，执行以下基线测试：

```bash
uv run --no-sync pytest tests/executor/test_cache_salt.py tests/executor/test_cache_marker.py \
  tests/corpus/test_tokenize_prompt.py tests/pipeline/test_trial_preparation.py \
  -q --tb=short --show-capture=no
```

基线结果：**106 passed in 9.09s**。仅证明实施前既有回归通过；新功能验收记录见[实现与验收报告](2026-11-13-cache-warmup-delivery.md)。

本轮实施范围不包含：通用Chat token前缀自动截取、后续live Turn的预构造、未来recorded Turn预填充、AgentX causal/graph额外静态预热、逐rank定向路由、循环期间补热、自动清空整个服务缓存、持久化原始正文或新warmup指标体系。

如后续需要精确Chat prefix-only，必须先完成最终模板/工具/多模态输入的token oracle和可无损发送的协议路径；不能通过裁字符串或改用另一个协议绕过这个前置条件。
