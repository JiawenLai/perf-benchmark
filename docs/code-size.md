# 代码规模与核心边界

2026-11-11 的响应捕获、进程/临时正文生命周期、质量契约与可靠提交回执均属于公共不变量，
按核心统计。`integrations/response_quality_judge.py` 仅实现具体 HTTP judge 协议和固定输出校验，
不管理队列、Run 或结果生命周期，按 integration 统计；没有移动公共代码或提高软限制。

当前工作树的规模、职责分类、相对 HEAD 增量与超限无 warning 的行为由
`tests/core/test_code_size.py` 检查；11,000 仍是软限制。历史性能测试继续使用已锁定的
源码清单检查当时的规模预算，不把历史零增长条件应用于当前工作树。

核心是所有 Plugin 必须遵守的领域、测量、执行和资源不变量的公共底座。代码规模按职责分类，
不按实现语言、是否可选、是否位于请求热路径判断。Python、Rust、手写 SQL 统一统计物理行，
包括手写 `.pyi` 契约、空行、注释和 docstring。第三方依赖本身不计入；仓内手写的依赖封装仍按职责分类。

## 分类

`app/task_records.py` 和 `app/task_retention.py` 管理工作台的任务登记、目录删除和定期维护，按 application 统计。
它们调用 SQLite Saver 的归档校验和读写租约；正式 Run 身份由 Coordinator 接收，计时与结果事实仍由原有公共执行路径负责。

工作台设计升级新增 `app/control_config.py` 只读取所选 YAML 并生成白名单启动摘要，
`app/redaction.py` 复用应用展示与实验 evidence 的凭据检测。二者按精确路径计入 application；
不承担 Run/Trial 生命周期、请求执行、计时、指标公式、队列或可靠结果交接。原有凭据检测从
`app/evidence.py` 提取后仍计入生产总量，没有移动公共核心能力，也没有改变软限制。

总首页由独立的 `benchmark-hub` 包渲染。perf 仓库内的 `app/results/web.py` 负责注册路由，计入 application。

| 类别 | 内容 | 核心预算 |
| --- | --- | --- |
| core | 领域对象、生命周期、事实与契约、Registry、Coordinator、公共准备和输入流、执行与调度机制、连接/传输/计时、取消、队列、可靠结果交接、公共诊断生命周期 | 计入 |
| application | CLI 参数解析、配置文件读取、入口及版本声明；后续展示应用需明确登记 | 单独报告 |
| plugin | 显式注册的具体 Stage 实现目录 | 单独报告 |
| hook | 已登记的具体 Hook 实现 | 单独报告 |
| integration | 具体 Prometheus/OTLP 转换及独立消费程序 | 单独报告 |
| corpus | 独立离线数据集工具 | 单独报告 |

`core/pipeline/runtime` 是主要核心区域。`plugins/__init__.py` 的公共注册与 catalog 也计入核心。
Rust HTTP/PyO3 与 Python 请求准备承载连接、测量及资源约束，均计入核心，不因具体 Executor 使用而排除。
`corpus/rust/src/lib.rs` 只负责 Run 外的生产 Trace hash 正文生成，按离线 corpus 职责计入 corpus；
`corpus/cache.py` 只复用 `dataset generate` 离线产物，不管理 Run 的结果或请求执行生命周期，按 corpus 计入；
`corpus/synthetic.py` 实现 Run 外的 string/tokenid 合成算法与长度分布，按 corpus 计入。
`corpus/agentx_chains.py` 仅在离线准备中恢复 WEKA 上下文链与源区间关系，按精确路径计入 corpus。
`corpus/agentx_reconstruction.py` 只在离线准备里，按 AgentX 1.0.7 记录上下文重建合成 token 几何
（`agentx_requests`）。公共契约是该函数返回的离线请求行；唯一生产依赖方向是
`corpus/trace_prepare.py` 调用它，公共 Host、Executor 与结果交接都不导入该模块。
它不参与 Run 执行、测量时钟或结果生命周期，按精确路径计入 corpus。
AgentX 新增的 `pipeline/preparation/graph_replay.py`、共享 `pipeline/scheduling/causal.py`
和 `sticky.py` 承担公共计划、依赖执行和路由机制，全部计入核心；没有借 Plugin 目录排除公共能力。
`corpus/prefix_cache.py` 只解析调用方传入的 Prometheus 文本，计算 vLLM prefix cache counter 差分；
它不发起采集、不参与 `dataset generate`，也不拥有 Run 生命周期或正式指标公式。
`integrations/prefix_cache_observation.py` 在正式 Trial 前后抓取配置的 vLLM `/metrics` 端点，
也支持独占 vLLM 准备流程的单地址采集。它调用上述离线计数器差分函数，采集失败记录不可用原因，
按精确路径计入 integration。
`corpus/text_workloads.py` 只在 `dataset generate` 的离线线程内生成 Embedding/Rerank 文本负载、
Parquet 和本地计数画像，复用现有 tokenizer、长度采样与 RowsWriter。它不参与 Run 生命周期、
请求执行、正式指标计算或结果交接，按精确路径归入 corpus；公共 Host 不导入该模块，未移动公共代码或放宽门槛。
`corpus/inspect.py` 只执行 Run 外的只读 Loader schema 检查和离线选前/选后画像，
不参与 Run 执行、正式测量或结果持久化，按 corpus 计入。
`_native` 中的注册代码仍按其公共扩展边界计入核心。

Observation 的边界按职责拆分：`core/observation.py` 的事实与时钟、
`pipeline/contracts/observation.py` 的契约、`runtime/observation.py` 的进程与通知生命周期、
`runtime/observation_discovery.py` 的注册文件发布与清理生命周期计入核心。
`integrations/observation_export.py` 的 Prometheus/OTLP 转换、`integrations/diagnostic_queries.py` 的有界 Prometheus 数值/来源时间读取和 `app/observe.py` 的消费程序、Alloy 目标格式转换属于具体集成。共享查询模块不拥有 Run 生命周期、采样、缓存或正式指标计算。
`app/pareto.py` 只从 ResultReader 读取已提交 Trial 指标，为 HTML 报告生成单次 `sweep.values` 的 Pareto 投影。
它不重算 TTFT、ITL、TPOT，不改吞吐公式，也不参与 Run 生命周期，按精确路径归入 application。
`app/cache_warmup.py` 承担在线缓存准备计划、输入作用域校验与临时正文资源管理，新增文件按默认规则计入核心。
`app/cache_warmup_dataset.py` 复用已有输入 Host 准备独立预热数据并管理其正文生命周期，
同样按默认规则计入核心；`PreparedCorpus.from_selected` 的公共解码入口也计入核心。
`AttemptInput.cache_domain` 与 `CacheWarmupFact` 契约也计入核心；未增加排除项或调整软限制。
缓存预热的导出摘要复用既有 `app/results/projections.py` 只读展示边界，按原 application 分类计数。
`app/live_tui.py` 只管理终端显示子进程、只读快照拉取和 Rich 布局，按应用层计入；
`runtime/observation.py` 与 Coordinator 新增的进程交接仍按公共生命周期计入核心。
混合文件按核心计入，避免逐行挑选有利范围；不为调整计数移动代码。

`deploy/gpu/remote.py` 只负责 SSH 认证、部署文件传输与远端部署命令，属于部署工具；
Run、Observer 和 Rust Trial 的生命周期仍由现有公共 Host 管理，没有搬移或复制核心能力。

## 门槛与报告

- 核心采用 **11,000 物理行软限制**：不超过时输出 `ok`，超出时输出 `over_soft_limit`。超限只报告提示，不使测试或 CI 因行数失败，也不产生 Python warning。
- 各类别和全部生产源码同时报告；相对 HEAD 的增量使用**当前分类规则重新统计 HEAD**，包含新增与删除的源码。
  没有 Git 历史时基线明确显示 `unavailable`，不将缺失基线当作零行。
- 统计调整导致的重新归类与实际代码删减分别说明。历史验证报告保留当时的统计口径和结果；当前限制以本节为准。
- 测试、示例、基准脚本不计入生产源码预算；Rust crate 的 `tests/` 和 Cargo `target/` 同样排除。

执行 `uv run pytest tests/core/test_code_size.py -q` 查看分组报告和门槛结果。

历史性能验收的核心预算绑定各自的 lock TIP 和合入验收证据的提交。九项历史测试从固定清单汇总逐文件物理行数，继续检查当时的 11,000 行上限、零增长及指定的 10,963 行值。清单记录生产源码树、分类器、插件目录和源文件的 Git 对象 ID，普通测试在浅克隆或源码归档中也能执行这些断言。

本地包含历史 Git 对象时，运行 `uv run python -m tests.performance.historical_core` 可按当时的分类规则重算并核对清单。当前工作树的规模由上面的常规报告检查。

## 新增文件与职责变化

`tests/core/test_code_size.py` 是分类与计数的可执行清单。除已注册的具体 Stage 实现目录外，
非核心文件使用带职责说明的精确路径清单；新增未分类文件和目录默认计入核心，
即使位于 app、hooks、corpus 下也不自动排除。失效或重复的排除路径使测试失败。

修改分类时说明文件的职责、公共契约和依赖方向。具体实现中出现公共生命周期或测量能力时，
应将公共能力恢复到核心统计范围；不能利用已排除的目录隐藏公共代码。
新增独立 Plugin 仍遵循显式注册规则，公共 Host/support 不随具体实现目录被排除。

## 精简原则

跨 Run 准备缓存的源身份契约、文件校验/原子发布和 BlobStore 只读映射生命周期属于公共
preparation，继续计入核心；没有将其归入离线 corpus 或具体 Loader 来规避预算。
新增能力不自动放宽核心硬门槛，最终验收仍由 `tests/core/test_code_size.py` 判断。

优先删除重复状态、重复转换和重复资源管理，复用项目已有成熟组件。不要仅为了少几行而增加转发层、
泛化框架、压缩排版、删除必要注释或弱化校验。不给单个文件设置机械的行数硬上限。

评估事实转换时保留可变领域对象与不可变测量/持久化事实的隔离。相似的冻结函数只有在输入范围、
不可变保证和错误语义一致时才能合并。Metrics/Saver 已共用 AsyncBatchWriter，不再为计数增加包装。
Python 只保留请求准备与生命周期桥接；HTTP 收流、SSE 分帧与协议解码由 Rust 执行，旧 Python 执行模板及其专属测试已删除。

规模门槛通过只表示符合代码规模约束，不代表功能、性能或测量准确性验收通过。

请求分析新增 `app/report.py` 是离线 CLI 到既有 Exporter 的应用入口，按精确路径归入 application；
它不管理公共生命周期或测量。HTML/Standard 分组算法属于各自具体 Plugin，画像、事实、
Host 交接仍计入核心。实现通过共用实体结果字段、复用冻结与事实转换、只由 SelectorHost 校验
其生成的不可变顺序和 schema 消除重复；没有将公共能力搬到排除目录或提高门槛。

`app/results/http.py` 是应用层只读 HTTP 查询入口；`app/results/observation.py` 是 Prometheus/Tempo 具体外部集成。二者均不管理执行生命周期、测量公式或可靠结果交接。ResultReader 分页契约仍按公共核心职责计入。

`app/results/web.py` 只服务固定React静态资源和浏览器诊断导航信息，按精确路径登记为application。
它不读写正式事实、不管理Benchmark生命周期或租约，不承担指标公式或公共资源交接。
本次没有移动公共代码；所有新增静态服务代码仍计入application和全部生产源码总量，核心硬门槛保持10,200。

单页趋势增加的 MetricSeries、窗口时间字段和可靠交接继续计入公共核心。Stage Context 直接构造各自的冻结窄类型，删除重复的逐字段转发工厂；未移动公共职责或调整 9,000 行门槛。本次验证核心合计 8,997 行。

Stage 生命周期计时与可靠交接仍计入公共核心。本次将完成/失败/取消收敛到同一终态入口，
复用已有 Run measurement 提交通道，并合并输入 Plugin 的重复契约检查、删除仅被测试调用的
PreparedCorpus.payload 转发层；没有移动公共职责或提高门槛。当前核心为 8,999 行。

Trace 请求时间线的 Attempt 输出时间戳字段、采样截断和 ResultReader 采样过滤参数仍计入
公共核心。Metrics 批处理复用一次身份计算及同一来源身份校验，SQLite 读取复用已有 JSON
解码器；没有调整责任分类或放宽门槛。当前核心 9,000 行。图表、只读 HTTP 视图与基准脚本
不承担执行或测量生命周期职责。

`app/results/statistics.py` 是完整统计表的应用层投影视图：只通过 ResultReader 读取已保存的窗口、指标、分组与重复统计，做字段排列、筛选及显示格式化，不计算指标、不调整窗口、不管理队列或执行资源。按精确路径归入 application；未移动公共代码、修改计数方式或提高 9,000 行门槛。

`app/sweep_capacity.py` 只从已提交的 sweep 记录和 `workload_rps` 选出峰值吞吐点与 SLO 达标点，供 console 与 HTML 共用。它不决定搜索、不计算 TTFT/ITL/TPOT 或 goodput，也不参与 Run 生命周期或结果交接。这是只读报告投影，与 `app/results/statistics.py` 同类，统一放在应用层并按精确路径计入 application；具体 Exporter 不相互依赖。此次只修正原有 application 模块的路径，没有改变核心责任、分类口径或行数门槛。

2026-09-09 起，按用户决定将核心硬门槛改为 **10,000 行**，8,500 行预警与按职责统计规则保持不变。上面的阶段验证数字及 9,000 行门槛描述属于当时记录。当前核心 8,997 行；全量类型修复同时使 Trial 收尾复用已生成的事实，失败时只替换终态，删除重复构造入口。

2026-09-14 综合改进当前增量：有效性证据、来源时间保留、Normalization 准备入口、绝对时钟/
Gamma/ramp 和取消支持继续计入核心。具体 Trace / Completions 插件通过显式 catalog 登记，
按现有规则统计；没有新增排除清单、迁移公共代码或提高门槛。当前检查为 9,190 行，较 HEAD
增加 131 行；具体协议/来源源码另列入 plugin。该规模结果不代表五阶段计划已经全部完成。

剩余功能的新增职责登记：`app/control.py`、`app/tui.py`、`app/experiments.py` 是本地应用进程入口、
Rich HTTP 客户端和串行 YAML 组合，按 application 统计；`app/evidence.py`、`app/preparation.py` 是
EvalScope/实验配置关联与具体 vLLM/SGLang 服务适配，按 integration 统计。它们不管理 Attempt、
测量公式或可靠结果队列。没有重新分类任何已有文件。公共 causal 事实、Engine 资格等待、Rust
启动通知、快照 HTTP 准备、Trial 准备契约及 Host 交接仍全部计入 core，硬门槛仍为 10,000 行。

PyO3 组装目录 rust_bindings 不属于已注册具体协议目录，其绑定代码及 runtime/http/rusthttp 均计入核心。

## 2026-09-24 职责目录整理

公共准备、调度、执行、结果交接分别位于 `pipeline/preparation/`、`pipeline/scheduling/`、
`pipeline/execution/`、`pipeline/results/`；HTTP 请求准备及原生传输位于 `runtime/http/`。
这些移动没有改变公共代码的计数归属。Standard Metrics 的事实存储与窗口、分布计算仍属于
具体 Metrics Plugin；`app/results/` 的只读投影属于 application，其中外部诊断查询
`app/results/observation.py` 属于 integration。Prometheus/OTLP 转换移至
`integrations/observation_export.py`，继续按具体集成计数。

代码规模测试仅在与 HEAD 比较时按旧文件的原职责归类，以免纯路径移动显示为核心代码大幅缩减。
当前完整工作区核心为 9,828 行，硬门槛仍为 10,000 行。

## 2026-09-28 核心预算

用户已批准硬上限 10,200 行；8,500 行预警及按职责计数保持不变。
独立结果进程方案已撤回，当前 Metrics/Saver 分别由进程内单 writer 线程管理。

## 2026-10-15 核心预算

用户明确批准将硬上限调整为 10,500 行，8,500 行预警及按职责计数保持不变。
跨 Run 准备缓存、源身份契约和只读 mmap 生命周期仍计入核心；本次没有新增排除项或移动
公共能力。调整时核心 10,405 行，较 HEAD 增加 216 行，低于批准后的硬门槛。

随后精简缓存的重复状态、metadata 转换和资源管理，核心降至 10,390 行，较精简前减少
15 行、较 HEAD 增加 201 行。分类、8,500 行预警和 10,500 行硬门槛保持不变。

## 2026-10-20 后台 Hook 调用时限

`hooks/deadline.py` 只解析 `hooks.timeout_seconds`（及单条绑定覆盖）并给一次后台 Hook 调用加等待上限；超时取消后再等 1 秒固定宽限。
失败计数、worker 队列和 Run 状态仍由 `runtime/events.py` 持有。该文件不计算指标、不写结果、不管理测量时钟，
按精确路径计入 hook，不计入核心。`events.py` 只保留一行默认值、一行绑定覆盖和一次 `invoke_fact_hook` 调用。

## 2026-10-17 Desk 诊断摘要

新增 `app/results/monitor.py` 只将已有 Prometheus 服务、GPU 与客户端样本转换为有界的展示摘要，
沿用 `app/results/observation.py` 的外部集成职责，按精确路径登记为 integration。
它不产生正式指标、不写入结果、不管理压测执行或公共资源生命周期；没有移动既有公共代码。
ResultReader 新增的请求排序契约仍计入核心，SQLite 内的正式指标还原与排名属于具体 Saver Plugin。
预警与 10,500 行硬门槛保持不变。

## 2026-10-21 vLLM prefix-cache 窗口观测

`integrations/prefix_cache_observation.py` 只在 Trial 测量窗两侧抓取 vLLM `/metrics` 文本，
并调用 `corpus.prefix_cache.prefix_cache_counter_window`。它不重写差分、不改
`token_cache_*`，也不因观测失败改变 Run 状态。按精确路径计入 integration。
标准指标目录里的三个标量仍由 Metrics Plugin 发布，公共 Host 未增加采集逻辑。

## 2026-10-28 软核心回到 11,000 以内

`5c72e1a6`（#89 只改前端标签与测试；生产源码与 `14042314`、`f62b0a8f` 同为 12,189 行）之后，核心为 10,938 行
（相对该 tip −1,251）。其中 334 行是把离线 `corpus/agentx_reconstruction.py` 改记入 corpus；
其余 917 行是折叠公共 Python 括号内原有换行。测量、公式、插件目录和 Run 行为不变。

## 2026-11-14 缓存预热证据与路由

完整首轮/原始 ID 前缀计划、准备成本与目的地事实、Executor 的准备目的地契约以及正式启动间隔
均按现有职责规则计数。合并主干前核心为 11,291 行，相对当时 HEAD +276 行；比上一轮预热实现的 11,175 行
增加 116 行，超过 11,000 软限制。本轮未增加排除项、调整阈值或移动公共代码规避计数。
具体服务 preparation 沿用既有 integration 分类，结果投影与前端仍属应用层；新增计划模块保持核心分类。

集成主干 `ccffa7a7` 后核心为 12,927 行；按相同当前规则统计，该主干为 12,651 行，
缓存预热改动仍增加 276 行。主干新增的响应质量等公共能力一并计数，11,000 软限制保持不变。

## 2026-11-17 预热统一推理入口

移除准备目的地 override 和逐目的地事实，保留共享推理入口的输入覆盖、派发顺序与成本证据。
核心为 13,110 行，相对本轮基线减少 62 行；已有职责分类及 11,000 软限制保持不变。
预热并发仍使用已有有界 worker，不新增调度框架或正文队列。
