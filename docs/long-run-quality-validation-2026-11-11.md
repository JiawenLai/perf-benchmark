# 持续压测、监控与独立响应检查：实施与验证

首阶段功能实施日期：2026-11-11；2026-11-12 审计追补、完整本地回归及双引擎短测兼容验证已完成。

本页分别记录原开发工作区与更新主分支后的交付验证。历史测试数、核心规模和真实服务数据只对应当时的源码与环境。交付树保留主分支 `standard-window-v14`，新增质量结果使用 schema 23 / archive 2。

## 更新主分支后的交付验证

2026-11-12 在基于 `00d93978` 的独立交付工作树验证，共纳入 112 个预定文件。原开发工作区 1,242 个已跟踪文件、99 个范围内文件及 Git index 的摘要与集成前一致；未纳入原始 QA 结果或其他本地改动。

| 检查 | 交付树结果 |
| --- | --- |
| 依赖 | `uv sync --locked --all-extras --dev`、`uv lock --check` 通过 |
| 全仓 Python 与执行链覆盖率 | **3939 passed、62 skipped、2 deselected；97.38%；750.59 秒；无 warning** |
| 源码稳定性 | 489 项 Python 源码、测试、覆盖率配置及锁文件摘要前后一致 |
| 前端 | 41 个文件、472 项单测和 TypeScript/Vite build 通过 |
| 浏览器 | 11 项通过：全天密集曲线、精确悬停、迟到桶替换、暂停恢复、请求详情及手机布局；使用合成 fixture |
| Rust | workspace debug/release 各 89 项通过；fmt、Clippy `-D warnings` 通过，原生文件与验证摘要一致 |
| 静态与独立复核 | 65 个变动 Python 文件的 Ruff、diff 检查、文档/配置校验及集成范围审查通过 |
| 核心规模 | **12,651 行，较集成基线 +1,636**；超过未调整的 11,000 行软限制 |

首次完整运行因交付虚拟环境缺少声明的 OpenTelemetry 可选依赖而失败一项（3832 passed、74 skipped、2 deselected），原失败日志保留。补齐依赖后 12 项定向复验及上述完整回归通过；没有改动生产实现或锁文件。另清理了一处测试文件未使用导入。详细覆盖率口径和证据文件见 [覆盖率补测记录](executor-coverage-2026-11-12.md)。其余证据位于 `.qa-evidence/long-run-delivery-2026-11-12/`。

本节为集成交付的本地验证，没有重新执行真实服务性能或 24 小时测试。下文真实 judge 固定语料失败、短测质量容量失败和长稳未验收边界保持不变。

## 原开发工作区实施与验证

当时按已批准方案实施，尚未 commit 或 push，保留工作区原有改动。用户随后授权独占远端测试机并部署所需服务，已创建独立 SGLang 服务与两套隔离客户端。正式性能指标的公式、时间边界、统计人口和不可用语义不变。响应检查独立开关默认关闭；开启配置见 [示例](../examples/response-quality.yaml)，完整约束见 [响应检查说明](response-quality.md)。

最终验收范围按用户最新要求“都做短测兼容验证”收口：SGLang、vLLM 的基线/候选小规模闭环均已完成，
不再执行原拟定的四格 24h 矩阵，也不宣称长稳通过。真实 judge 固定语料的失败及短测容量失败继续保留，
不因兼容性通过而改写。短测收口时复核的 465 个生产/测试 Python 文件与当时成功全套运行后的摘要一致。

用户随后要求执行链综合覆盖率超过 95%。本轮补充测试和提高门槛的最新结果见
[Python 执行链覆盖率补测](executor-coverage-2026-11-12.md)：新增 38 例，最终 **3620 passed、51 skipped、2 deselected，无 warning，综合覆盖率 97.38%**，失败门槛提高至 95%。下文的 93.65% 保留为此前验证记录。

## 2026-11-12 审计后追补

- 修复 judge JSON 对象分配预算、UTF-16 绕过、独立 checker 发布/计时、实际结束时间截止和有界资源收尾；增加显式可选 `enable_thinking`，缺省不改变模型模板参数。A/A2 独立复审通过。
- 整合复审补齐异常/取消时的 Metrics finalize/close → quality → Saver 顺序，复用同一资源释放动作并保留原始异常；10 项生命周期和 31 项相关回归通过，SYS-R1 已关闭。
- occupancy 改为私有 SQLite 有序索引，窗口查询只取前置状态与所需记录，再由原 DuckDB 精确公式计算；2,000/40,000/200,000 历史下诊断均为 115 SQLite VM steps、11 DuckDB rows。迟到更新使用严格后继和合并区间，每轮最多发布四桶；不保存无界历史 dirty set。B 复审通过。
- SQLite/Parquet 完整 8,641×8 点、恰好 80,000 成功/80,001 拒绝；浏览器校验迟到桶替换、精确 UTC 悬停、三次实际值及切窗/暂停。实际隔离 Grafana 的曲线、Stat、Table 与 Reader 一致，保存后重载及更换容器复用卷仍保留。共享 Grafana 账号只有 Viewer，未声称在那里成功保存。
- 真实 SQLite 长读快照使 WAL 从 0 增长至 98,624 字节，释放读事务后 checkpoint 回到 0；页限触发 `SQLITE_FULL=13`，Saver 失败/取消并保留既有提交。Metrics 临时盘和 DuckDB spill 限制也有真实引擎故障用例；宿主磁盘 ENOSPC 不由这些测试替代。
- 新增 [资源验收入口](../benchmarks/long_run/README.md) 和固定质量语料入口。资源脚本 14 项定向测试通过，独立复审发现并关闭模式默认值、孤儿进程、目录权限及退出竞态问题。中断的全套日志保留：431 passed、33 skipped、2 deselected，明确不算全套通过。

真实 judge 固定 14 例单次结果为 **10 匹配、1 漏报、3 `invalid_verdict`、0 误报**；验收未满足。
规则在适用的 12 例中全部匹配，另 2 例语义问题不适用；mock 仅验证协议。
没有重新评判到通过，也没有保存原始模型输出；三项协议/解析错误未进一步归因。
随后真实服务最小流程中，基线/候选各完成 4 个正式请求，候选规则/judge 各 4 条事实无缺失，
schema 22/23 分别由各自 Reader 校验全部封存内容，进程已退出。
该流程连通性证据不改变固定质量语料的失败结论，也不构成性能通过。

追补证据位于 `.qa-evidence/long-run-completion-2026-11-12/`、
`long-run-completion-{A,B,D-quality,D-storage}-2026-11-12/` 和
`long-run-monitoring-completion-2026-11-12/`。最小流程的前两次输入准备失败（缺少必填身份及 tokenizer 路径）
未发模型请求，原始配置/日志与 v3 修正原因均保留。全部真实小语料请求仅执行一次。

资源对照采用 `501c241` 加本轮开始前已有的 Saver 修改作为基线；该修改的原始 patch 保留，
避免将用户已有修复计入本任务性能差异。两套 Linux 客户端使用一致的 Python 3.13.18 与锁定依赖，
分别新编译原生扩展；实际 56 项原生捕获回归通过。真实短测结果及缺口见下节；24h 矩阵按最新范围不再执行。

追补后的最终完整命令为 `uv run pytest --cov --cov-config=tests/executor/coverage.ini`：
**3556 passed、51 skipped、2 deselected，865.84 秒；执行链综合覆盖率 93.65%**。
无 warning，465 个生产/测试 Python 文件的前后摘要完全一致。日志与 JUnit 为
`python-system-final.log/xml`。前端 427 项及 build、Rust debug/release/fmt/Clippy 再次通过。
核心规模为 **12,939 行，较 HEAD +1,976**，超过 11,000 软限制，如实报告。
前一轮完整覆盖率运行的 1 个新工具测试失败（3550 passed）已修复为直接引用正式原因码契约，
独立 7 项通过；为 SYS-R1 中断的普通全套（2014 passed）保留为未完成运行，不冒充通过。

## 真实 SGLang 短矩阵

同一独占主机、关闭 radix cache 的固定镜像、两套相同 Python/依赖、相同 128 条固定数据，
seed=42、max_tokens=64、natural EOS、temperature=0、thinking=false。
固定 C2 与 constant RPS1 各比较 baseline/off、candidate/off、rules、rules+judge，共 8 格，
每格发送 120 秒、执行一次。全部 3,326 个正式请求成功，schema 22/23 的同源封存均校验通过。
下表直接使用各 Trial 的 `overall` 正式窗口；RPS1 的实际请求支持窗口约 119.1 秒，
不要用 CLI 启动到退出时长重算这些正式吞吐。

| 模式 | 请求数 | workload RPS | TTFT p95 ms | TPOT p95 ms | E2E p95 s | 客户端采样 RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline off C2 | 734 | 6.1100 | 52.12 | 16.10 | 0.468 | 320.23 |
| candidate off C2 | 735 | 6.1104 | 52.21 | 16.13 | 0.467 | 310.10 |
| candidate rules C2 | 738 | 6.1345 | 48.09 | 16.09 | 0.465 | 432.39 |
| candidate rules+judge C2 | 639 | 5.3091 | 66.41 | 18.55 | 0.533 | 452.46 |
| baseline off RPS1 | 120 | 1.0076 | 33.23 | 13.82 | 0.419 | 277.54 |
| candidate off RPS1 | 120 | 1.0075 | 31.00 | 13.82 | 0.418 | 280.23 |
| candidate rules RPS1 | 120 | 1.0075 | 32.88 | 13.87 | 0.419 | 425.20 |
| candidate rules+judge RPS1 | 120 | 1.0075 | 32.98 | 13.87 | 0.421 | 440.12 |

这是一轮短测差异，未设性能通过结论；judge 与被测服务共用 GPU，其延迟和吞吐变化包含算力竞争。
**C2、worker_concurrency=2 的质量容量未满足**：两个 checker 均记录 639 条事实，
540 条完成、99 条 `queue_full`；pending 高水位 64，最大排队 15.567 秒。
RPS1 的 rules+judge 为两个 checker 各 120/120 完成、无错误/缺失；规则单独运行也完整。
所有格结束时 pending/spool/copy reservation 归零，无 cleanup_pending。

Linux 客户端每秒资源采样、正式结果和封存证据完整；Windows 原主机采样器仅留下首条样本后退出，
没有完整的 GPU、物理盘连续轨迹，**本轮不是完整主机资源验收通过**。
harness 的 `evidence_complete` 与停止条件不包含质量 error_count，因此第 4 格容量失败后
仍执行了后四格；这一事实保留，未改写退出状态或丢弃结果。
原始 310 个取回文件及校验记录在 `short-matrix-02/remote-final/`，逐格派生摘要在 `short-matrix-02/summary.json`。

后续按预声明执行了两个独立实验，每格仍只运行一次，原失败证据保留。
`worker_concurrency=3` 的 C2 格完成 618 个请求，规则与 judge 各 618/618 完整，
error/missing/unmatched 均为 0，pending 高水位 5，最大排队 275.54 ms。
四个连续 30 秒段的 sampled pending 均值为 3.40、3.47、3.53、3.47，未观察到该短测内持续累积；
结束时 pending、spool 和 worker copy reservation 归零。副本高水位 7,077,888 字节，仍在原 16 MiB 预算内。
这为选择 worker3 长跑提供短时容量依据，不代表 24h 容量或通用语义判断通过。

相同 YAML 的 RPS1 queryoff/queryon 各完成 120 个请求，无失败或取消。外部进程以 1 Hz 调用
public Reader 并序列化：121 次查询中 120 次有值、首轮 1 次空集，无读错、漏 tick 或溢出；
最多返回 91 行，`std` 保持 0 行。Reader 延迟 p95 为 1.56 ms、最大 11.20 ms，
查询进程采样 CPU 增量 0.25 秒，采样 RSS 峰值 131.89 MiB（不含启动前 CPU，完整进程 CPU 另存）。

| RPS1 对照 | TTFT p95 ms | TPOT p95 ms | E2E p95 ms | workload RPS |
| --- | ---: | ---: | ---: | ---: |
| queryoff | 32.975 | 13.820 | 418.120 | 1.007536 |
| queryon | 32.165 | 13.872 | 419.104 | 1.007549 |

以上是一轮固定顺序的描述性差异，没有统计显著性或性能通过结论；查询只覆盖本地 Reader 与序列化，
不包含 HTTP、Grafana、浏览器或已积累一天数据的查询规模。终态选定曲线在 SQLite/Parquet 逐行一致。

新 utility-only 监控容器先经过 60 秒无模型负载寿命验证，随后覆盖本轮约 465 秒、连续 94 条样本，
最大间隔 5.001 秒，正常退出 0，GPU 读取无错误，服务和客户端容器身份不变。
D/F 物理最小余量分别为 283,608,317,952 和 651,548,819,456 字节；该证据不补写前序缺失轨迹。
全部 172 个取回文件及 tar 摘要核对记录保存在 `followup-01/`，`analysis.json` 保存各格正式指标来源与诊断。
真实 24h 矩阵从未启动。此前的容量预算和独立在线监督准备已按用户最新范围停止。
原资源 harness 的预算只在终态判定；QA 监督包装器尚有 controller/worker/live observer 资源漏计，
未作为可运行交付、未部署。其局部 fixture 通过和所有失败日志保留，不能作为长跑或完整资源验收证据。

## vLLM 短兼容验证与服务恢复

用户指定的固定镜像 `befccf0e7e40…` 实际报告 vLLM 0.32.0。同一模型、context 32,768、
max sequences 8、GPU memory utilization 0.80、prefix caching 关闭；使用原四条固定输入，
基线和候选各执行一次、各成功完成 4 条正式请求。每格另有 1 条准备 warmup；候选 judge 也使用该服务。
schema 22/archive 1 与 schema 23/archive 2 分别通过本版 Reader 校验，SQLite/Parquet overall 逐值一致。
候选 rules、judge 各 expected=recorded=complete=4，error/missing/unmatched 均为 0，收尾无残留。
这是固定输入下的短链路兼容性，不是 vLLM 性能、语义准确率或长稳通过。

vLLM 在固定 600 秒等待内约 301.4 秒达到健康状态；测试后已停止并保留，退出 0、无 OOM。
原 SGLang 容器已恢复，约 202.1 秒后 health=200，实际 `disable_radix_cache=true`。
恢复后的 StartedAt、init PID、boot ID 与 cgroup 身份已保存。
只读 host PID/cgroup 探针已验证这些身份；默认 WSL distro 的 `/proc` 不属于 Docker daemon 的 PID namespace，
不能用它判断服务进程是否存在。

完整证据保存在 `vllm-compat-01/`；正式结果包 SHA-256 为
`862c1ad546804535efc8b9e7896c43147f63380f29052794ac989e2392cbb48f`，远端、本地一致。
无 GPU CLI help 的设备推断失败及首次过长 SSH 命令的失败均保留；正式 vLLM 启动与两个模型负载格各只执行一次。

按最终短测范围收尾时，先确认无活跃压测或探针，再停止本轮 SGLang 与 CPU runner；vLLM 已停止。
SGLang/vLLM 均退出 0；空闲 runner 的 PID1 在停止宽限后退出 137，`OOMKilled=false`，并非压测 Run 失败。
三个容器最终 PID 均为 0，端口 30000 无监听，GPU 占用从 14,689 MiB 降至 1,169 MiB。
没有删除容器、数据卷或结果，也未改动历史服务。收尾的 34 项证据已校验，见
`short-compat-closeout-01/closeout.md` 与 `SHA256SUMS`。当前没有本轮运行中的测试服务。

## 已落地

- 10 秒正式曲线支持现有吞吐 HM；统计项在 SQLite/Parquet count 和 limit 前过滤，已选点超过 80,000 明确拒绝。密集图表保留全部点、缺口和悬停值，限制逐点 DOM marker。
- 无并发上限调度回收完成 Task；occupancy 实时查询只计算前置状态与窗口内变化，收尾按 4096 行 Arrow 批读取。分位数和时间加权公式没有改为近似。
- 原生回答捕获、独立发送线程、子进程接收/临时盘、规则和 HTTP judge 构成完整路径。预算耗尽、检查超时或子进程故障记录错误与覆盖缺失，负载不等待 judge。
- Attempt × checker 的不可变事实进入现有可靠 Saver；批提交回执决定正文删除。SQLite/Parquet Reader 提供分页和汇总，七天明细到期后永久 summary 可独立读取。schema 为 23，archive 为 2，旧版本直接拒绝。
- 工作台显示简单的检查进度与覆盖，Grafana 可查询完整正式指标及结构化质量数据，外部导入质量报告维持原有身份。

## 首阶段验证记录（追补前）

最终普通全套通过，结束时钟修正通过 16 项定向回归；执行链覆盖率、前端与 Rust 检查通过。两次成功的全仓运行均核对了前后 Python 源码摘要，未发生漂移；最终报告没有 warning。

| 验证 | 已取得的证据 |
| --- | --- |
| 依赖锁 | `uv lock --check` 通过 |
| 最终普通全套 | `uv run pytest`：3466 passed、51 skipped、2 deselected，524.70 秒；JUnit failures=0、errors=0 |
| 全仓覆盖率验证 | 结束时钟修正前：3463 passed、51 skipped、2 deselected；执行链语句/分支综合覆盖率 93.65%，达到 90% 要求；后续时钟修正未修改该执行链或覆盖率配置 |
| 前端全套 | 40 个文件、427 项通过；TypeScript/Vite build 通过 |
| 原生回答捕获 | 最终 56 项通过；执行器/原生回归 718 项通过 |
| Rust | 最终源码的 workspace debug/release 测试、fmt 和 Clippy `-D warnings` 全部通过 |
| 真实进程功能闭环 | 原生 SSE → 实际 helper → 模拟 HTTP judge → SQLite → Parquet 通过；judge 阻塞不阻止后续压测请求发送 |
| 生命周期 | 提交后删除、双取消、部分启动失败、父/子进程死亡、队列/字节/文件超限、权限不足、收尾截止等回归通过 |
| 独立复审 | 原生 5 项问题及重复字段隔离问题、启动所有权问题均修复并定向复验 |
| 合成全天曲线 | 8,641 个相交 10 秒桶、SQLite/Parquet 一致性、80,001 已选点拒绝、浏览器 marker 上界通过 |
| 核心代码规模 | 最终工作区 12,627 行，较 HEAD +1,664，超过 11,000 软限制；21 项规模检查通过，无 warning。包含原有未提交改动，不将全部增量归因于本任务 |

首轮全仓命令为 `uv run pytest --cov --cov-config=tests/executor/coverage.ini`：3452 passed、6 failed、51 skipped、2 deselected；执行链语句/分支综合覆盖率 **93.65%**，达到 90% 要求。此轮没有记为全套通过。

五个失败来自当时历史性能脚本重复强制“核心 ≤11000 且相对 HEAD 零增长”。原开发工作区删除了这些重复硬断言。交付时保留更新主分支对历史源码清单的固定预算检查，不交付这一删除；当前工作树仍由 `tests/core/test_code_size.py` 报告软限制，不改变性能 fixture。另一个 AgentX 失败为 `preparation inputs changed while building the cache`：准备缓存会校验整个 Python 包的源码摘要，本轮并行修复期间源码确有修改。保留该保护，并在源码固定、无并行构建的条件下执行最终全套。

原始日志保留在本机：首轮 `/tmp/response-quality-full.log`、`/tmp/response-quality-full.xml`；成功的全仓覆盖率输出为 `/tmp/response-quality-final.log`、`/tmp/response-quality-final.xml`。Rust 最终日志为 `/tmp/response-quality-rust-{debug,release,clippy}-final.log`，前端为 `/tmp/response-quality-frontend-{tests,build}.log`。

末次复核发现：质量清理失败及收尾取消会再次调用 `Run.finish()`，重写已完成的结束时钟。新增 2 个领域状态用例和 2 条真实 Saver 生命周期回归均先复现失败；修正为仅首次记录 `finished_at` 和 monotonic end，终态仍可更新。修正后 16 项相关测试通过，日志为 `/tmp/response-quality-clock-{red,pipeline-red,green}.log`；包含此修正的最终普通全套输出为 `/tmp/response-quality-terminal.log` 和 `/tmp/response-quality-terminal.xml`。

## 资源诊断与未验收项

200,000 条合成 occupancy 的旧/新时间加权值及稳态窗口一致；新读取方式缩小 Python 工作集。该诊断不统计 DuckDB/Arrow 原生分配，不能证明整个进程组 RSS、临时磁盘峰值或真实 24h 复杂度。

以下没有获得真实验收证据：

- 固定目标压测机、同模型与负载下的固定并发/RPS 24 小时基线和候选对照；用户最新选择双引擎短测，本轮不再执行这项。
- 质量开关对照的完整主机轨迹和长期稳态证据；已有单次 120 秒客户端/正式指标对照及容量失败，见上节。
- 共享 Viewer 权限 Grafana 内的保存操作；隔离 Grafana 的保存/重载/逐值核对已完成，见追补记录。
- HTTP/parser 额外内存与操作系统 IPC 缓冲的实际峰值；payload 预算与有限副本约束不等于 OS 级整个进程 RSS 硬限额。
- 真实评估模型的广泛语义效果；固定 14 例已有失败证据，不能外推为可靠的通用语义判断能力。

首阶段没有真实资源。追补阶段已核实独占 RTX 4070 Ti SUPER 16 GiB 主机与 Qwen3.5-4B，
按用户提供的固定 SGLang/vLLM 镜像准备。当前被测服务与 judge 共享单 GPU，性能干扰需单列；
没有提高门槛、用最好一轮替换失败或把模拟结果标记为真实性能通过。

## 实施取舍

1. 在已授权的当前非主分支工作区做窄修改，保留原有未提交内容；不复制或重置有改动的工作区。协作编辑会影响源码指纹，因此最终验证固定源码。
2. 用户批准的有界临时正文取代早期“正文不落临时盘”提案；正式结果、日志、Trace 仍无正文。异常退出不恢复评判，临时文件可能保留到下次安全清理。
3. 规则和 HTTP judge 都在子进程，原生端只做有界文本捕获。主进程仍承担捕获与 IPC 成本，不承诺零干扰。
4. 启用时要求显式有限预算；judge 只在其子开关开启时要求端点和模型，没有默认被测 GPU 或外部服务。
5. 检查收尾截止不覆盖可靠 Saver 提交等待；命令可能继续等待正式回执。不能通过提前删正文或丢检查事实制造按时成功。
6. 正常顺序的 Responses 多内容段支持去重；异常/交错顺序保守标记捕获不可用，保持正式请求结果，不为不确定输出构建无界索引。
7. 临时正文删除持续失败属于资源收尾故障：保留 `cleanup_pending` 和失败 Run，不声称清理完成。检查 verdict 的失败与 HTTP 事实仍独立。
8. 核心规模超限如实报告，不移动公共代码、压缩排版或提高软限制。
