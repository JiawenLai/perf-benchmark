# 逐响应内容检查 Implementation Plan

交付说明（2026-11-12）：本页保留原开发工作区的计划与执行快照，验证数字不是更新主分支合并树的回归结果。用户随后已授权本任务 commit、提交 PR 并合并；下文未授权记录仅描述早期阶段。

最终范围更新（2026-11-12）：用户选择“都做短测兼容验证”。SGLang、vLLM 的短测兼容闭环均已完成；24h 准备已停止，相关未勾选项保留为未执行，不再属于本次待交付。真实 judge 语义失败与短测容量失败仍按原证据记录。

执行更新（2026-11-12）：用户后续批准有界临时 spool，规则与 judge 均在独立进程执行；随后又授权独占远端测试机及部署所需服务。早期不允许部署/使用被测 GPU 的限制由该次明确授权在对应验收范围内覆盖，当时尚未授权 commit/push。
以下保留早期设计来源；最终批准范围覆盖早期三份文档，明确被替代的提案仅作历史说明，不构成当前待办。实际接口与配置见 [独立响应检查](../../response-quality.md)。已勾选表示该条行为或验证已有证据，不表示真实模型质量、性能或 24h 验收通过。旧文件名/命令按已落地的对应套件核对，不能把未执行的原拼写当作已运行命令。

本地完整验证为 **3556 passed、51 skipped、2 deselected，执行链综合覆盖率 93.65%，无 warning**；前端 427 项及 build、Rust debug/release/fmt/Clippy 通过，A/A2、B、C 功能审查通过，SYS-R1 已关闭。证据及边界见 [实施与验证报告](../../long-run-quality-validation-2026-11-11.md)。

真实 judge 固定 14 例已执行一次：**10 匹配、1 漏判、3 invalid_verdict，验收失败**；规则在适用的 12 例全部匹配，另 2 例不适用。真实 C2/RPS1 三种质量开关短对照已执行；C2、worker=2 出现每 checker 99 条 queue_full，容量不满足。该轮 Windows 连续主机资源采样缺失，不能据此声明完整资源验收通过。预声明的 worker=3 后续格已完成两个 checker 各 618/618，无错误或缺失，短时队列未持续累积；queryoff/queryon 各 120 个请求完成，新采样器全程 94 条记录完整。这些后续证据不改写前轮失败；24h 未启动。

原始状态依据保存在本地 `.superpowers/sdd/2026-11-11-long-run-monitoring-quality-design/` 的 `approved-plan.md`、`completion-A-report.md`、`completion-A-review.md` 和 `completion-D-quality-storage-review.md`，不随仓库交付。可交付的验证摘要及失败边界见 [实施与验证报告](../../long-run-quality-validation-2026-11-11.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 实施计划形成时未获 commit/push 授权；后续交付以用户最新明确授权为准。

**Goal:** 对实际返回的回答执行脚本和评估模型检查，正文检查后释放，逐 Attempt 保存可靠、无正文的判定及覆盖事实。

**Architecture:** Executor 负责协议文本语义提取，公共 Host 负责临时正文预算、移交、独立 worker 与清理；内容检查是可选能力，不增加第九个 Stage。检查终态沿现有 Saver 队列提交，独立于 HTTP 成功/失败和性能指标。现有 Trace/Hook 只可观察无正文摘要，不承担完整覆盖。

**Tech Stack:** 现有 Rust/PyO3 HTTP 执行链、Python asyncio/独立进程、现有 HTTP 库、SQLite/Parquet、ResultReader、现有 React/Grafana。

**Spec:** [需求与实施总计划](../specs/2026-11-11-long-run-monitoring-quality-design.md)。

## Global Constraints

- 只把当前回答交给 judge，不发送提问、参考答案、live history、隐藏 reasoning 或工具参数；首版检查可读性和内部异常，不评事实真伪或相关性。
- 所有目标 Attempt 均有覆盖账；重试独立，无文本/非文本/部分输出明确记录，不能默默略过。
- 正式结果、日志、Trace、异常文本、SQLite、Parquet 和缓存不得保存回答正文或 judge 原始回复；按用户最终批准，允许独立检查进程持有受字节/文件预算约束的临时正文 spool，全部必需 checker 事实取得可靠提交回执后删除，异常退出只清理、不恢复评判。
- 真实 judge 端点的日志/正文保留策略须与上述要求一致；只确认本项目不落盘时，不得宣称端到端不存正文。
- 保留原始 HTTP 状态与测量时间；内容失败不改成 HTTP 失败，不影响 Scheduler 重试和准入决策。
- 规则/judge 超时、超限、故障或未处理不记通过；完整性不足时全量质检验收不成立。
- 运行中任务、队列和正文按条数与字节共同限制，覆盖移交及进程间同时存活的副本；不只限制队列条数。
- 不创建平行结果库，不增加第三条正式结果转交队列；新增检查工作队列仅持有有界临时响应任务。
- 默认关闭此能力；启用后为完整检查，不设置抽样率。模型和资源参数由执行前校准冻结，不默认占用被测 GPU。
- 原生前端仅显示简要质量状态、异常数和覆盖不足提示；完整质量指标、组合查询和自定义面板均通过现有 Grafana 提供，不新增复杂质量分析页面。
- 本计划中新建公共 Host、契约和配置均按核心行数计入；不得通过放入 integrations 规避归属。
- 实施前阅读 `docs/plugin-runtime.md`、`docs/request-analysis.md`、`docs/observation.md`、`docs/code-size.md` 与分层存储设计。

## Review Focus

1. 单轮/末轮回答当前不会因 continuation 而保留：新增检查必须独立覆盖；任务 2。
2. Responses 同时出现 delta 和终态全文：不能重复拼接与误报重复；任务 2。
3. judge 队满、进程退出、取消、长流超限：正文预算归还且必需检查有终态；任务 3。
4. 正文中包含提示注入、代码、多语引文或敏感内容：按不可信数据处理，不落日志，不把合法文字自动判乱码；任务 2、3。
5. Run 在质量检查完成前结束或进程异常退出：正式请求保留，缺失质量结果可对账且不显示为通过；任务 1、4。

## 拟定的窄接口与文件所有权

以下保留原实施提案，实际能力已落地；其中部分名称与路径已调整，以 [独立响应检查](../../response-quality.md) 和实施报告为准。例如原生捕获位于 `rusthttp/src/quality.rs`，规则在 `runtime/response_quality_rules.py` 的独立子进程内执行；原生捕获与 worker 对应测试为 `tests/executor/test_native_response_capture.py`、`tests/runtime/test_response_quality_worker.py`。本表不表示仍需创建一套平行接口。

| 文件 | 职责 |
| --- | --- |
| 新建 `core/response_quality.py` | 冻结 QualitySettings、严格解析和安全配置摘要。 |
| 新建 `pipeline/contracts/response_quality.py` | `QualityIdentity`、`ResponseQualityFact`、结果状态及窄接口。 |
| 新建 `runtime/http/rusthttp/src/response_quality.rs` | 有界文本收集、规则状态和临时句柄；不解析具体协议。 |
| 各 Executor 的 Rust decoder | 提取回答片段，区分 reasoning/tool/refusal，处理协议 delta/终态语义。 |
| 新建 `runtime/response_quality.py` | 预算、句柄接管、任务状态、独立 worker、timeout/drain。 |
| 新建 `integrations/response_quality_judge.py` | 具体评估模型适配和固定 schema 解析，不拥有生命周期和正式测量。 |
| 现有结果契约、Saver、SQLite/Parquet Reader | 可靠保存及读取无正文质量事实。 |
| 现有结果 API、Grafana 与前端摘要 | 全部无正文质量事实可查询，Grafana 负责完整分析，前端仅保留关键状态。 |

表中路径均相对 `perf_benchmark/`，前端另见任务 4。

### 事实定义

- `QualityIdentity(run_id, trial_id, session_id, turn_id, attempt_no)`；不新增领域层级。首版仅支持单候选回答；开启质检时，在有效 Trial/Executor 请求配置确定后、发送前拒绝多候选配置。服务意外返回多个候选时保存 `error/unsupported_multiple_candidates`，不能仅检查首个后声称完整。后续多候选能力需要先可靠保存期望候选集合，不预建接口。
- `ResponseQualityFact(identity, checker_id, checker_version, status, complete, input_chars, checked_chars, reason_codes, started_ns, finished_ns, config_fingerprint, judge_model=None)`。
- `status` 仅允许 `pass | fail | inconclusive | not_applicable | error`；自由文本理由禁止入库。规则与 judge 分别产生事实。
- 原因码为有限集合，例如 `repetition_suspected`、`unexpected_script`、`incoherent`、`partial_response`、`size_limit`、`queue_full`、`judge_timeout`、`invalid_verdict`、`worker_exited`、`no_text`。
- `complete` 指目标回答是否完整检查，与成功/失败判定独立。部分输出即使未发现异常也不能作为完整 pass。
- `input_chars/checked_chars` 是覆盖计数，不能作为 token 或性能吞吐事实。
- `QualitySummary` 按 checker 分别保存/返回 `expected_count`、`recorded_count`、`complete_count`、五种状态计数、`missing_count`、`unmatched_count` 和版本身份。`expected_count` 来自当前范围全部已提交 Attempt × 该 checker 的启用配置，包含失败/取消；`recorded_count` 是与这些 Attempt 匹配的质量终态数，`missing_count=expected_count-recorded_count`。尚无匹配 Attempt 的质量事实单列 unmatched，不计通过。complete_count 仅统计完整执行的适用检查，not_applicable 不计完整通过。页面分别展示记账覆盖和完整检查数，不用一个比率隐藏 no_text/partial/error。

### Host 与持久化接口

- `ResponseQualityRuntime.submit(identity, handle) -> None`：非阻塞接管有预算的临时句柄；无法接管时释放句柄并可靠发布 error，不等待空位影响后续调度。
- `ResponseQualityRuntime.close(*, cancelled: bool) -> Awaitable[None]`：停止接收，在有限期限内结束/取消所有已接管任务，发布终态并归还预算。
- `SaverRuntime.write_quality(fact: ResponseQualityFact) -> None`：snapshot 后提交到既有 Saver writer；满队列和 writer 故障沿现有 Run 失败路径传播。
- `ResultReader.quality_page(run_id, *, trial_id=None, turn_id=None, attempt_no=None, checker_id=None, status=None, offset=0, limit=50) -> RecordPage`。
- `ResultReader.quality_summary(run_id, *, trial_id=None) -> tuple[QualitySummary, ...]`：每个 checker 返回一项；缺失不能折算成 pass。

选择直接通过公共 Saver 写入独立质量事实，是因为 judge 会晚于请求终态完成。不得等待 judge 才释放 HTTP 执行名额，也不得把晚到质量结果写成第二次冲突的 Attempt 终态。

规则或快速 judge 也可能先于 Metrics 队列中的 Attempt 落库。质量表按身份独立保存，允许先到后关联，不依赖 Attempt 已存在的即时外键；匹配与缺失通过可靠数据查询完成，不在进程中保存所有历史身份等待父记录。Run 收尾后仍有 unmatched/missing 时，质量完整性验收失败并保留相关事实。

## Task 1：建立无正文质量事实的可靠闭环

**Files:**
- Create: `perf_benchmark/core/response_quality.py`、`perf_benchmark/pipeline/contracts/response_quality.py`
- Modify: `perf_benchmark/pipeline/contracts/__init__.py`、`results.py`
- Modify: `perf_benchmark/pipeline/results/saver.py`
- Modify: `perf_benchmark/plugins/saver/sqlite/schema.py`、`__init__.py`、`archive.py`、`parquet_reader.py`
- Create: `tests/saver/test_response_quality.py`

**Interfaces:** 上述 `ResponseQualityFact`、`write_quality`、`quality_page`、`quality_summary`。

- [x] 使用 mock checker 先打通事实→Saver→Reader：同一 Attempt 两个 checker 各有一条终态，重试身份不合并，重复相同事实幂等、冲突终态拒绝；分别覆盖质量先到、Attempt 先到及交错提交。
- [x] 测试正文/自由文本理由/非法状态不能进入事实；缺一条 checker 结果时 summary 明确缺失。失败、取消、no_text、partial、error 均不能从分母/状态表消失；质量先到时 unmatched 可见，父 Attempt 提交后正确匹配。
- [x] 扩展 ResultRecord 类型及既有可靠 writer；质量明细跟随请求 details 生命周期，永久 summary 保存不含正文的聚合与配置身份。
- [x] 更新 schema 版本，旧 schema 立即拒绝，不做 migration；归档同源校验与 summary 独立读取同步覆盖新事实。
- [x] 运行 `uv run pytest tests/saver/test_response_quality.py tests/saver/test_metric_storage.py`，验证 SQLite/归档、晚到结果、writer 错误及缺失检查对账。
- [x] 在文档中固定：内容质量状态与 HTTP/Run 执行状态分开；强制全量检查的质量资格由覆盖事实决定。

## Task 2：在协议解码边界加入完整规则检查

**Files:**
- Create: `perf_benchmark/runtime/http/rusthttp/src/response_quality.rs`
- Modify: `perf_benchmark/runtime/http/rusthttp/src/types.rs`、`http.rs`、`binding.rs`、`lib.rs`
- Modify: `perf_benchmark/plugins/executor/openai_chat/rust/src/decoder.rs`
- Modify: `perf_benchmark/plugins/executor/openai_completions/rust/src/decoder.rs`
- Modify: `perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs`
- Modify: `perf_benchmark/runtime/http/native_result.py`、`rust_executor.py`、`request.py`
- Create: `perf_benchmark/runtime/http/rusthttp/tests/response_quality.rs`
- Create: `tests/executor/test_response_quality.py`

**Interfaces:**
- 公共 `ResponseQualityBuffer` 提供 `push_answer(fragment)`、`finish(complete)`、`abort(reason)`，协议语义提取留在 Plugin。
- native 终态通过私有 `quality_handle` 移交正文所有权；领域对象和 MeasurementFact 不携带待评文本。
- 规则结果转换为 `ResponseQualityFact`；独立于 live continuation。

- [x] 固定正常/异常 fixture：中文英文、合法代码/emoji/引文/专名、跨 chunk UTF-8、跨 chunk 失控重复、异常控制字符、异常脚本混入。
- [x] 为每个文字协议覆盖 stream/nonstream、单轮/末轮/live、delta+终态去重、失败/取消的部分正文；非文本协议记录 not_applicable。
- [x] 规则先输出明确疑似类别；语言允许范围和重复阈值配置化并版本化，用上述固定 fixture 校准，不将所有非中英字符一概判错。
- **已由最终方案替代（历史注记）**：原“原生增量规则”提案改为原生仅有界捕获、规则与 judge 在独立检查进程执行。received_ns/completed_ns 的原时钟边界与单响应/全局捕获预算已验证。
- [x] 所有退出路径释放句柄和预算；正文不写日志/Trace/SQLite。测试故意包含唯一敏感哨兵，扫描结果及日志确认不存在。
- [x] 运行 `uv run pytest tests/executor/test_response_quality.py`；Rust 在 `perf_benchmark/` 下执行相应测试并检查原时钟、取消、exactly-once 释放测试。

## Task 3：接入独立评估模型 worker，不影响原负载语义

**Files:**
- Create: `perf_benchmark/runtime/response_quality.py`、`perf_benchmark/integrations/response_quality_judge.py`
- Modify: `perf_benchmark/pipeline/coordinator.py`、`context.py`、`perf_benchmark/app/main.py`
- Modify: `perf_benchmark/core/response_quality.py`
- Create: `tests/runtime/test_response_quality.py`
- Create: `tests/integrations/test_response_quality_judge.py`

**Interfaces:** `ResponseQualityRuntime.submit/close` 与安全发布 callback；冻结 settings 注入窄 Context，不暴露原始 Run config。

- **已由最终方案替代（历史注记）**：原“16 bytes/32 bytes/队列 2”是早期具体 fixture 提案。最终范围要求覆盖有界内存、IPC、spool、文件及并发预算；已通过小预算、超限、移交副本、进程故障和严格 judge 协议测试，worker slot 使用经复审的保守副本预算。该旧数值组合不是额外验收门槛。
- [x] 配置严格拒绝未知字段；启用时要求明确模型/端点与有限资源参数。鉴权从既有安全来源读取，不进入配置事实或异常文本；显式多候选配置在发送前失败，不建立不可重建的候选覆盖分母。
- [x] 验证默认关闭路径：不创建 worker/队列、不额外收集回答、不加载评估 SDK；统计与请求执行行为和未增加此能力前一致。
- [x] judge 只接回答正文和固定版本评分规则；被测回答是不可执行数据，judge 不拥有工具权限；只接受有限枚举/数值结果，不保存原始推理或自由文本理由。
- [x] 每个适用响应提交 judge，不增加抽样。规则检查、judge 检查独立记账；队满/超限立即产生错误事实并释放正文，标记质量覆盖不足。
- [x] 不等待 judge 才返回请求完成；假 judge 延迟不改变已冻结 HTTP 时间和既有发送时钟。单独统计检查排队、耗时、执行错误与资源开销。
- [x] Coordinator 在 Saver finalize/close 前汇合所有质量任务并等待质量事实可靠提交；取消、worker 退出和收尾超时均留下明确终态。硬退出后 Reader 仍能从 Attempt 与配置识别缺失检查。
- [x] 运行 `uv run pytest tests/runtime/test_response_quality.py tests/integrations/test_response_quality_judge.py`。未选真实模型时，仅声明 mock judge 验证通过。

## Task 4：前端提供简要质量状态，Grafana 提供完整质量面板

**Files:**
- Modify: `perf_benchmark/app/results/queries.py` 及现有 HTTP 路由注册
- Modify: `frontend/src/pages/Requests.tsx`、`frontend/src/pages/RunDetail.tsx`
- Modify: `deploy/observation/overview.json`、`docs/request-analysis.md`、`docs/observation.md`、`docs/grafana-metric-access.md`（由监控计划创建）
- Create: `tests/observation/test_response_quality_results.py`
- Create: `frontend/tests/response-quality.test.tsx`

**Interfaces:** Reader 的 `quality_page/quality_summary`；结果 API 不接收或返回正文，现有 Grafana/Infinity 可查询全部返回字段。检查队列、内存和耗时等诊断通过现有诊断数据源提供并标明采样语义。

- [x] 前端只增加简要质量状态、异常数、覆盖不足提示和 Grafana 详情入口；不新增复杂筛选、自由图表或多维质量分析页。
- [x] Grafana 可配置规则/judge 各自的覆盖、全部判定状态、异常类别、缺失、版本、耗时与执行错误；分母来自所有目标 Attempt 及已冻结 checker 配置，保留不可用原因。
- **已由最终方案替代（历史注记）**：原逐身份前端/Grafana 跳转提案不属于最终必需范围。已落地简要质量状态、请求 Attempt 状态/原因码，以及支持身份筛选的结构化质量 API/Grafana 查询；不提供正文回放，外部导入质量报告仍独立。
- [x] API/Reader、前端摘要及 Grafana 配置保留独立质量状态、partial/error/missing 与重试身份，不把覆盖不足显示为全通过；实际退出/超时和部分结果由对应生命周期测试验证。原列举场景不另要求每个组合都在真实 Grafana 重跑。
- [x] 将全部质量字段加入 Grafana 指标访问覆盖表并测试同源数值；仅终态可用的判定显示终态，不虚构历史评分，不把 checker 原始文本塞到 Prometheus label。
- [x] 运行 `uv run pytest tests/observation/test_response_quality_results.py` 与 `npm --prefix frontend test -- tests/response-quality.test.tsx`，再执行前端 build。

## Task 5：验证开销、质量边界和长稳覆盖

**Files:**
- Extend: `benchmarks/long_run_resources.py`、`benchmarks/long_run/README.md`
- Create: `tests/fixtures/response_quality/` 中的固定正常/异常样本及说明
- Update: 本计划与总计划中的实测状态，运行证据另存 benchmark 产物目录。

- [x] 对规则与选定 judge 使用同一固定样本集，分别记录每类误报、漏报、inconclusive、执行错误，不用一个总分掩盖边界。
- [ ] 固定服务、数据集、seed、C/RPS、轮数，比较检查关闭、仅规则、规则+judge 三种配置的 CPU/RSS、尾延迟、实际负载、质量队列和字节峰值。
- [x] 在目标 RPS 下测 judge 服务能力；如果无法完整处理全部响应，明确容量不满足，不能用抽样或丢任务冒充需求完成。
- [x] 完成 `uv lock --check`、`uv run pytest`；涉及 Executor/公共请求生命周期时执行 `uv run pytest --cov --cov-config=tests/executor/coverage.ini`，综合语句与分支覆盖率不低于 90%，不排除生产路径达标。
- [x] Rust 改动在 `perf_benchmark/` 执行 `cargo test --workspace --locked`、`cargo test --workspace --release --locked`、`cargo fmt --all --check`、`cargo clippy --workspace --all-targets --locked -- -D warnings`。
- [ ] 真实模型服务与数据集可用时执行 `PERF_BENCHMARK_REAL_E2E=1 uv run pytest`；随后按总计划固定矩阵完成 24h 验收，直到质量 drain、Saver close 和封存结束。
- [x] 运行结果中保留原请求事实、全部失败和检查缺失；正文清理后不声称能复核原回答，语义模型判定不称为事实正确性证明。

## 当前验收边界

最终批准范围已替代的规则执行位置、具体小预算 fixture 和逐身份跳转提案见上述历史注记，不列为当前待办。已勾选的功能以现有行为测试、独立复审和完整本地验证为依据，不要求补跑早期命令拼写或逐项重建 RED 日志。

Task 5 中完整资源对照及固定 24h 矩阵没有取得通过证据；用户最终选择双引擎短测兼容，24h 本轮不再执行，短测也不替代长稳结论。已执行的固定语料和容量测量分别保留真实 judge 失败、worker=2 队满结论。共享 Grafana 的 Viewer 权限是该实例的操作边界，隔离实例真实保存已完成，不作为产品功能阻断。

## 完成定义

- 用户指定的每个目标响应都能核对规则与 judge 状态；不存在无记录漏检或把错误记为通过。
- 回答正文、judge 原始输出和凭据不进入正式持久结果、日志或 Trace；回答正文仅允许进入已批准的有界临时 spool，受所有权、预算、可靠提交后删除和异常退出安全清理约束。judge 原始输出不写入 spool。
- 所有正常、失败、取消、超时路径结束后，待检查句柄、进程任务和字节预算归零。
- HTTP/测量事实与内容质量判定独立；资源竞争通过同条件对照实测，缺少环境时保留未验收。
- 原生前端只有关键质量摘要，所有无正文质量指标与诊断均可在现有 Grafana 中查询和配置面板。
- 默认关闭时不启动 worker、不额外收集回答正文，也不加载评估 SDK。
