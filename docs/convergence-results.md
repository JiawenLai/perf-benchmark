# 架构收敛与持续持久化：实施及验收记录

> 本文是当时版本的测量/研究记录。当前 Plugin、Attempt 和 Hook 接口以 [公共执行模板](plugin-runtime.md) 为准。

日期：2026-09-02。基线：`6099ebf`。没有增加运行时依赖或修改锁文件；提交与合入决策见第 7 节。
实施工作树没有 `.codegraph`；定位时只读使用相同基线主仓的 CodeGraph，再用当前工作树源码
和测试核验。诊断期间未创建索引、未修改主仓。

核心链路改造已落地，功能回归通过；**客户端性能尚未证明稳定达标，行数软目标也未达到**。
不能将本轮称为全部验收完成。完整的最新架构见
[architecture.md](/Users/zcw/.codex/worktrees/af7c/perf-benchmark-refactored/docs/architecture.md)。

## 1. 已实现的链路

```text
Turn / Session 终态事实
  -> Metrics 有界队列
  -> DuckDB owner thread：批内派生标量、保留必要聚合输入
  -> publish_results(ComputedResultBatch)
  -> Saver 有界队列
  -> SQLite owner thread：校验、orjson 序列化、事务提交

Trial：排空事实与发布 -> 聚合窗口 -> 写汇总 -> flush SQLite
Run：聚合 sweep -> finalize -> ResultReader -> 后台 Exporter
```

两个队列分别固定为 8,192 条记录，按实际记录计数；每批最多 100 条，组批最多等待 100 ms。
复用一个 AsyncBatchWriter 实现，不增加第三条结果队列。flush 包含处理和结果发布，SQLite
flush 确认提交。正常取消排空已接受事实；过载或 writer 错误令 Run 失败，保留已提交结果。
数据库自身已经失败时不保证还能更新其最终状态，也不承诺硬终止前未提交数据可恢复。

| 实施部分 | 当前结果 |
| --- | --- |
| 契约 | 新增 ComputedSessionResult、ComputedResultBatch、ResultPublisher；Sink 使用 write_results/flush |
| 持续落盘 | 完成的 Turn 连同标量指标直接发布给 SQLite；Session 终态指标也由 Metrics 生成 |
| Metrics | 删除 raw_turns/response_samples 持久暂存表和收尾 Turn 分页、JSON 重建路径；分布家族合并查询，Trial 数据内部释放 |
| 资源 | Run/Trial 使用 AsyncExitStack；PreparedCorpus 独占 BlobStore；先停准备流再关闭 runtime；清理保留原始错误 |
| 插件边界 | StageContext 不暴露 RunContext/config；expected_repetitions 由 Sweep Trial 参数提供 |
| 数据选择 | 后台线程直接对 Arrow metadata 执行 DuckDB 查询；保留重复顺序键、精确 limit、完整 Session/前缀校验 |
| 持久化与导出 | owner thread 校验及 orjson 原生 dataclass 序列化；ResultReader 验证和完整 Rich 报表在后台执行；Exporter 不导入标准 Metrics 实现 |
| 协议与安全 | 保留 aiohttp、分段发送、原始接收时间戳和有界解码；HTTP 错误不读取响应正文；非有限数、正文及凭据字段仍拒绝持久化 |

保留八个 Stage、全部 Normalization、两个 Scheduler、所有指标与窗口合同；没有新增 retry、
开放环、恢复、ORM 或 Actor 框架。Trial 开始前全量创建轻量 Session/Turn，正文发送仍为
active C + ready C；未 admitted 的预建对象不写成取消/失败记录。

## 2. 验证结果

环境：macOS arm64、CPython 3.12.9、DuckDB 1.5.5、PyArrow 25.0.1。
复用本机已有虚拟环境，`PYTHONPATH` 指向当前工作树；没有为验证改变依赖版本。

| 检查 | 结果 |
| --- | --- |
| 基线普通测试 | 135 passed、9 skipped |
| 改造后普通测试 | 157 passed、9 skipped，无 warning |
| 指标差分 | 与基线比较 29,648 个指标点、108 个 Turn 结果、6 个 Trial 诊断，一致；浮点 rtol/atol 均为 1e-12 |
| 真实模型 E2E | 本机 Ollama `qwen3.5:0.8b`，openqa 示例，30 个 Turn，通过 |
| 静态及构建检查 | uv lock --check、ruff check、compileall、git diff --check 通过 |
| 客户端性能守卫 | 提交前单次完整复核通过，详见第 7 节；此前重复对照仍出现失败，门槛没有降低 |

差分包含缺失 usage、非流式、零 ITL、失败/取消 Turn、跨窗口完成，以及包含失败重复实验的
sweep。`quantile_disc`、`stddev_samp`、cohort、权重、availability/reason、bootstrap 算法和
种子不变。差分是本次离线验证，不是新增的运行时兼容层。

新增行为覆盖包括：另一个请求仍在执行时独立连接读到 Turn 及 E2E 指标；尾批 flush 无重复；
正常取消只保存 admitted 工作；慢/失败 Hook 不丢核心事实；writer 过载、backend/publish
失败传播；单次关闭和原始异常保留；Exporter 失败更新 Run 状态；非有限数拒绝；自定义
Exporter 指标与窗口读取不在 event loop；Session 更新不扫描全部已存 Turn。

普通测试中跳过的 9 项是显式启用的真实模型、真实数据集和性能测试，不是假定通过。
真实模型和客户端守卫分别额外运行；准备性能另用同一真实 SWE 数据集实测。

## 3. 客户端性能：仍有验收缺口

上一轮完整守卫：C=1,000，warmup=5 s，duration=20 s，64 chunks/request，20 chunks/s。
正常 GC、正常数据库校验与提交，没有运行诊断 monkeypatch。

| 场景 | chunks/s | event-loop lag P99（ms） | 平均 in-flight | 队列满采样比例 |
| --- | ---: | ---: | ---: | ---: |
| raw | 19,482.45 | 1.936 | 1,000 | 0 |
| single | 19,406.05 | **10.992，不通过** | 1,000 | 0 |
| multi | 19,419.85 | 6.206 | 1,000 | 0 |
| full | 19,343.05 | **11.543，不通过** | 1,000 | 0 |
| hook | 19,454.80 | 5.640 | 1,000 | 0 |

- full/raw 吞吐比 99.28%，Hook/single 100.25%，均超过 95% 门槛；轻微超过 100% 不作性能提升结论。
- in-flight、队列满采样、server write 增长检查的数值均符合门槛。
- full 运行中独立连接读到 4,000 条已提交 Turn；Metrics/Saver 队列峰值分别为 5,300/622。
- 但 lag P99 要求所有场景 ≤10 ms，因此该次完整守卫失败，不能用其他达标项抵消。

基线本机首轮 full lag P99 也曾达到 10.352 ms、未通过。改造过程中 full 曾出现更大的延迟，
已排查并修复下面两个具体放大因素；仍不能据此声称最后的门槛已经稳定通过。

### 已确认并修复的性能问题

1. SQLite `INSERT OR REPLACE` 更新已有 Session/Trial 会先删除父行，持续落盘后触发子表外键
   扫描。独立实验中，100 个 Session 更新、10,000 个已存 Turn：约 600 万条 VM 指令/117.6 ms；
   原位 UPSERT 为 2,600 条/0.139 ms。完整 full 诊断中 Saver 每批平均从约 89.2 ms 降到 4.9 ms。
   已增加数据库 VM 工作量预算回归测试，旧替换行为稳定失败，新行为通过；不比较 SQL 文本。
   原理见 [SQLite REPLACE](https://www.sqlite.org/lang_conflict.html) 与
   [UPSERT](https://www.sqlite.org/lang_upsert.html)。
2. 测量期间观察到 gen2 GC 停顿。输出样本从 NamedTuple 改为同值的整数 tuple，保留字段、
   顺序、时间戳和计数。CPython 3.12.9 的普通整数 tuple 可以自动退出 GC 跟踪，tuple 子类不能；
   64,000 条样本的独立检查结果分别为 0/64,000 条仍被跟踪。
   依据 [CPython tuple 实现](https://github.com/python/cpython/blob/v3.12.9/Objects/tupleobject.c)。

此外 DuckDB 使用受 memory_limit 约束、可溢写的临时聚合表，不再为临时数据承担持久化 WAL。
16 MB 内存限制的独立验证产生约 80 MB 溢写，聚合结果正确。SQLite 耐久性设置未变。
见 [DuckDB temporary tables](https://duckdb.org/docs/current/sql/statements/create_table#temporary-tables)。

诊断中临时关闭 GC 的 full P99 为 7.35 ms，仅用于区分原因，**不计入验收**，生产代码没有
关闭 GC 或修改阈值。改用普通 tuple 后，默认 GC 的单独 full 采样曾达到 8.51 ms；最后完整
五场景仍失败，说明当前证据还不足以证明稳定达标。下一轮应先收敛这个性能缺口，再继续压缩规模。

后续已按确认范围完成重复诊断和局部候选对照：GC 与超限采样高度重叠，但紧凑样本候选仍有
2/3 轮不通过，未合入生产代码。详见 [P99 限定范围复查](performance-lag-investigation.md)。
随后获授权的[列式贯通原型](columnar-trace-prototype.md)减少了样本对象开销，但三轮完整守卫
的 full P99 为 9.613 / 11.671 / 11.474 ms；仍未稳定达标，原型没有应用到生产代码。

## 4. 同数据集准备对比

数据：本机 `swe_bench_openai_new_matched_v6`（约 2.0 GB），9,600 个 normalized Turn；
OpenAI Messages 单轮，batch_rows=32，选择 10 个 Session/10 个 Turn。每项独立进程，
基线与当前各用新 HF cache 做 miss，再复用各自 cache 做 hit；未并行运行这些测量。

| 指标 | 基线 miss | 当前 miss | 基线 hit | 当前 hit |
| --- | ---: | ---: | ---: | ---: |
| Loader open（s） | 9.247 | 9.117 | 2.787 | 3.279 |
| Batch read（s） | 0.045 | 0.043 | 0.042 | 0.041 |
| Normalization（s） | 16.792 | 16.750 | 16.567 | 16.459 |
| Selector（s） | 0.050 | 0.070 | 0.030 | 0.045 |
| Seal + decode（s） | 0.006 | 0.011 | 0.011 | 0.011 |
| 轻量对象创建（ms） | 0.055 | 0.061 | 0.051 | 0.055 |
| 总耗时（s） | 26.140 | 25.992 | 19.438 | 19.835 |
| 主进程峰值 RSS（MiB） | 2,097.0 | 2,142.5 | 2,148.1 | 2,130.5 |

分阶段时间互不重叠；normalization 已扣除 batch read 时间。RSS 不含 HF 缓存构建子进程，
不能把它当作整个进程树峰值。单次对比显示总耗时基本持平，不能声称列式 Selector 已实测提速。
复测入口：[benchmarks/preparation.py](/Users/zcw/.codex/worktrees/af7c/perf-benchmark-refactored/benchmarks/preparation.py)。
测量后已清理本次独立生成的两份临时 HF 缓存（共约 3.8 GB），原始数据未修改；缓存可重新构建。

## 5. 规模与尚未完成的目标

按 `perf_benchmark/**/*.py` 物理行数统计，含空行、注释、内嵌手写 SQL，以及新增未跟踪文件；
没有新增外部 SQL 文件转移行数。测试、文档、benchmark 不计生产代码。按目录作互斥分组：

| 模块 | 基线 | 当前 | 净变化 |
| --- | ---: | ---: | ---: |
| Pipeline（含数据准备底座） | 2,248 | 2,196 | -52 |
| Metrics | 2,010 | 1,933 | -77 |
| Saver | 716 | 644 | -72 |
| Exporter | 403 | 444 | +41 |
| Loader + Normalization + Selector | 1,207 | 1,217 | +10 |
| Executor + runtime | 1,158 | 1,112 | -46 |
| Scheduler | 186 | 177 | -9 |
| Core、Hooks、CLI、包入口 | 1,153 | 1,153 | 0 |
| **合计** | **9,081** | **8,876** | **-205（-2.26%）** |

6,500–7,000 行软目标未达到，也没有接近 6,000 行。本轮主要完成数据往返、持久化时序和
资源所有权调整；新增批处理/故障契约、通用指标展示抵消了部分删除量。仍保留完整协议解析、
60 项指标及五窗口语义、数据格式适配、正文隔离和行为校验，没有为行数删掉这些责任。

本轮停止条件不是“全部验收通过”：未完成项明确为稳定的 ≤10 ms 客户端 P99 和规模软目标。
没有引入 GC 全局开关、进程 Actor 或新框架来绕过当前问题；后续改变这些边界需要单独评估。

## 6. 复验命令

```bash
uv lock --check
uv run pytest
uv run ruff check .
uv run python -m compileall -q perf_benchmark tests benchmarks
git diff --check
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py -q -s
PERF_BENCHMARK_REAL_E2E=1 uv run pytest tests/e2e/test_openqa.py::test_openqa_example_with_real_ollama
```

本次实际执行时，通过 UV_PROJECT_ENVIRONMENT 使用已有虚拟环境，uv run 加了 --no-sync，
并设置 PYTHONPATH 为当前工作树。真实模型命令只在本机服务、模型、数据和 tokenizer 可用时运行。

## 7. 提交与合入决策

用户要求评估是否继续优化；若无需继续，则提交并合并到 master。本轮判断是暂不扩大性能
优化范围：两种样本容器候选都未稳定解决 P99，当前证据不足以支持进一步改变全局 GC、
transport 或进程边界。列式样本的内存收益单独保留为未应用补丁，不进入生产路径。

提交已有的持续持久化、接口收敛、资源所有权改造及其测试和诊断文档。该决定不等于性能
验收通过，不调整 10 ms 门槛；稳定 P99 和代码规模软目标继续作为已知未完成项保留。

提交前在生产工作树重新执行 `uv lock --check`、`uv run pytest`、ruff、compileall 和
`git diff --check`，均通过；普通回归为 **157 passed、9 skipped，52.12 s**，无 warning。
本次没有改变生产代码；真实模型 E2E 和真实数据集准备测量沿用实施阶段记录，没有重复执行。

额外在同一生产工作树运行默认负载的完整客户端守卫，无诊断探针、无列式原型：

```bash
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py -q -s
```

结果为 **1 passed，134.76 s**；各场景 event-loop lag P99 为：

| raw | single | multi | full | hook |
| ---: | ---: | ---: | ---: | ---: |
| 2.088 ms | 6.405 ms | 6.614 ms | 8.451 ms | 7.217 ms |

full/raw 吞吐比约 99.53%，hook/single 约 99.83%；平均 in-flight 均为 1,000，队列满采样比例
为 0，full 运行中读到 4,000 条已提交 Turn。本次通过不覆盖历史失败，仍未证明重复运行稳定达标。

master 与实施工作树起点均为 `6099ebf`，因此采用快进合并。主仓已有的调试配置删除与
未跟踪 CodeGraph 目录不属于本次提交，合并时保留；不 push、不重写历史、不删除分支。
