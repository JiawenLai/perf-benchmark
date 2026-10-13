# 短输出客户端容量：诊断与优化复测

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

基线：`1f23f4eb`；环境、fixture/hash、每轮原始输出随验证记录保存。
本记录是本地 Go fixture 的客户端实验，不是 vLLM/SGLang 服务验收。

## 已确认的停顿与改动

1. 首次 occupancy Arrow→DuckDB 追加在诊断轮耗时 1005.9ms；100ms 采样中
   Metrics 已消费计数保持 3900，排队数从 2048 增至 6764。独立冷进程拆分显示
   Arrow 构造约 181.6ms、DuckDB 注册约 24.3ms、INSERT 约 0.9ms；该过程首次加载
   pandas/numpy 等模块，后续同样批次合计约 1ms。并发环境还包含调度等待，不能
   将这约 1 秒全部算作导入 CPU 时间。
   saturation fixture 直接组装执行链，绕过真实 Loader/Normalization；一些正式 Run 的数据
   准备可能已触发这些懒初始化。因此该冷启动证据不能外推为所有真实 Run 的首要瓶颈。
2. Standard Metrics `open()` 在 owner thread 通过零行 Arrow batch 完成真实注册、
   INSERT 和 unregister 路径。没有虚构 Session/Turn/occupancy，没有改变队列或正式事实。
   初始化失败仍在发压前失败并关闭资源。
3. 实时时间线只请求自身展示的统计项；不需要截尾均值时，省去为截尾均值执行的
   每指标全样本排序。最终完整统计仍执行原公式、原排序；均值仅可能有浮点累加顺序
   的末位差异，测试同时核对值、单位、来源、availability 与分母。
4. SQLite JSON 校验合并字典键检查和递归遍历；编码层直接处理校验后的 dict/list，
   避免再次进行 Mapping/dataclass 判定。正文/凭据、非有限数、长字符串、非字符串键
   和不支持的类型仍拒绝；writer 故障仍保留此前提交。

## 诊断范围

`client_saturation.py --profile` 增加完整结果转交耗时、SQLite SQL/事务退出耗时、
批处理与追加的首值/中位数/最大值/最大值位置/累计值，以及每 100ms 的生产、消费、
排队计数。`written` 指 backend 成功处理的记录，不等于 Observer 已读到的提交位置。
包含关系的阶段计时不能相加；事务退出在错误路径也可能执行 rollback。
采样不是精确峰值探针，warmup 期间失败时既有 measurement 队列峰值可能为零。
探针会扰动调度，诊断轮不参与无探针容量判定。

固定事实回放：

```bash
uv run python benchmarks/result_pipeline.py --requests 10000
```

每请求一个 Session/Turn/Attempt、四个输出事件、六条 occupancy 变化，共九条事实。
所有事实提前构造；Metrics 和 Saver 都按现有 headroom 节流；两者完成后核验 SQLite
三张请求表的行数。临时 SQLite 不作为用户 Run 结果交付。该实验隔离了 HTTP/Engine，
不能用其 requests/s 或较低队列峰值声称达到 C1000。

## 复测方法

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --duration 20 --warmup 5 --chunks 4 --repetitions 1 --json
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --duration 20 --warmup 5 --chunks 64 --repetitions 3 --json
```

4 chunks 对照依次执行 baseline→candidate，共三组，测试/回放不与容量测量并行。
只替换本次修改的 Metrics backend/storage/distribution/timeline 与 SQLite plugin 文件，
两者使用相同当前 harness、Go fixture、8192 队列、100 条批次和 100ms 最大组批等待。
失败轮完整保留，不将其提前退出后的低 CPU、低吞吐或 P99 当成性能收益。

## 准入保护的修正

仅有前述计算/编码优化时，三组交替对照仍有过载；C500/4 chunks 又复现了 Saver
积压。因此额外修正公共 Host 的准入检查：

- Coordinator 显式向 MetricsRuntime 注入 Saver 的 `wait_for_headroom`，和结果发布
  callback 一起构成这条结果通道的写入与准入边界。Backend 不读取队列或 Scheduler。
- 有并发限制的执行在 Session 启动、初始持久化与 occupancy 生成之前检查余量；
  请求准入处保留原检查。等待复用 Engine 的取消机制，取消/故障时未启动的 Session
  与 Turn 保持 pending，不生成伪终态。
- 等待不发生在 HTTP 接收和响应计时区间内。不调整队列容量、批次上限、writer 数量，
  不捕获过载后重试或丢弃事实。超出保护能力仍按原路径失败。

初次三轮 C1000/4 chunks 完整结束，但实际平均在途仅约 497–552；这只说明结果链路
能够通过节流保持完整，不说明已具备 C1000 的目标压力能力。harness 现在把明确的
资格要求交给既有 Metrics Backend（overall、最短 duration、调度 lag 10ms、压力容差
5%），输出其 `trial_validity`，并将其写回临时 SQLite TrialFact。资格公式没有移入
benchmark。harness 退出码仍表示执行/事实是否出错，容量判读还必须检查`trial_validity.status`。
较低实际压力下的尾延迟变化不能用来证明同压力性能提升，也不构成服务端性能结论。
正式资格的 overall offering 窗口与 harness 剔除 warmup 的 HTTP 窗口不同，不混同数值。

## 容量边界与限制

修正前 headroom 只检查 Metrics 队列即时深度小于 2048，而且检查时已开始生成新 Session
事实。修正后检查两级队列并前移；它仍不是为每个在途请求逐条预留结果槽位的硬保证。
扩大队列只能吸收有限突发；持续生产超过消费时仍会失败。此次保持负载模型、八 Stage
职责、测量时间点、单 writer 与过载失败语义，不用降低实际压力来伪装容量达标。

## 冷启动拆分复现

在新 Python 进程运行以下命令，直接测底层路径（生产 Backend.open 已主动初始化）：

```bash
uv run python - <<'PYCODE'
from time import perf_counter
from tempfile import TemporaryDirectory
from perf_benchmark.plugins.metrics.standard.storage import (
    _arrow_table, _duckdb_connection, _OCCUPANCY_SCHEMA,
)
with TemporaryDirectory() as directory:
    db = _duckdb_connection({}, directory)
    db.execute("CREATE TEMP TABLE occupancy(trial_id VARCHAR, kind VARCHAR, at_ns BIGINT, value BIGINT)")
    rows = [("trial", "in_flight", i, i % 1000) for i in range(4000)]
    for repeat in range(4):
        start = perf_counter()
        table = _arrow_table(rows, _OCCUPANCY_SCHEMA)
        converted = perf_counter()
        db.register("batch_facts", table)
        registered = perf_counter()
        db.execute("INSERT INTO occupancy SELECT * FROM batch_facts")
        inserted = perf_counter()
        db.unregister("batch_facts")
        print(repeat, {"arrow_ms": (converted-start)*1000,
                       "register_ms": (registered-converted)*1000,
                       "insert_ms": (inserted-registered)*1000})
    db.close()
PYCODE
```

## 实测结果

完整原始记录、失败轮、三组对照脚本、源码摘要和变更补丁保存于
[`client-capacity-2026-09-28.json.gz`](../benchmarks/reports/client-capacity-2026-09-28.json.gz)。
归档中的对照脚本会临时替换指定源码，只应在独立实验 checkout 中复现。

### 固定事实消费能力

三个 baseline→candidate 配对，每次 10000 请求 / 90000 固定事实，三张 SQLite 表均完整：

| 配对 | 基线 requests/s | 优化 requests/s | 吞吐变化 | CPU 时间降低 |
|---|---:|---:|---:|---:|
| 1 | 3627.05 | 4173.29 | +15.06% | 13.57% |
| 2 | 3603.45 | 4259.65 | +18.21% | 14.88% |
| 3 | 3623.47 | 4094.64 | +13.00% | 11.58% |

这里比较计算/编码优化；父 Session 初始持久化在计时前完成。它不是完整 HTTP 链路容量。

### C1000/4：准入保护交替对照

相同计算/编码实现下，只切换“仅请求处检查 Metrics”与“Session 前检查两级队列”：

| 配对 / 方式 | 执行结果 | 平均 HTTP 在途 | requests/s | CPU 秒 | RSS MiB | Metrics/Saver 采样峰值 | TTFT/E2E P99 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 原检查 | 预热期过载 | — | — | — | — | — | — |
| 1 两级前移检查 | 完整，压力不足 | 591.8 | 1141.20 | 31.73 | 361.0 | 6820/3733 | 1094.6/1276.0 |
| 2 原检查 | 过载 | — | — | — | — | — | — |
| 2 两级前移检查 | 完整，压力不足 | 554.3 | 1229.75 | 32.03 | 418.1 | 7425/3775 | 1173.7/1329.9 |
| 3 原检查 | 完整 | 951.8 | 472.40 | 31.61 | 351.8 | 2532/3740 | 2884.1/3033.9 |
| 3 两级前移检查 | 完整，压力不足 | 534.6 | 1101.10 | 31.52 | 391.2 | 7396/4639 | 1292.3/1448.9 |

原检查 2/3 过载，新检查 0/3 过载；此前新检查独立三轮也无过载。单个原检查成功轮
不能当成稳健基线，实际压力又不同，因此不据此宣称同压力吞吐/P99 改善。
这些对照的资格导出还遗漏了 execution_status，额外报告 execution_unknown；该导出问题
已修正并添加回归断言。原始记录未回填；不能将该组当作“压力资格通过”证据。

最终冻结代码的独立诊断轮：无 writer error，33978 个请求成功且已提交；Metrics 接受/消费
376760 条、Saver 接受/消费 139638 条。Metrics Backend 返回 execution_status=succeeded、
status=indeterminate，唯一原因为 concurrency_pressure_outside_tolerance；overall offering
窗口实际压力 622.46、load_ratio=0.62246。HTTP 测量窗口平均在途 535.13。两者窗口不同。

诊断采样的相邻约 100ms 区间中，Saver 最大生产速率约 30279 records/s、最大消费速率约
17856 records/s；两项最大值不一定来自同一窗口，也不是持续容量。累计批次墙钟：Metrics
计算 4.62s、结果转交 1.44s、Saver 18.45s；Saver 内部 SQL 9.55s、事务退出 6.26s。
这些时间包含线程调度/GIL/存储等待，不能全部归为纯 SQL 或 fsync CPU 成本；转交与两级
writer 的时间存在并行，不能求和当作 Run 时长。后续容量工作应继续围绕 Saver 完整消费
周期验证；本次没有扩大批次或放宽持久化语义。

### 冻结代码的可复现负载

20 秒测量、5 秒预热、同一 Go fixture；以下六轮都无 writer/协议/准确性错误，资格为 pass：

| 负载 / 轮次 | 平均 HTTP 在途 | requests/s | CPU 秒 | RSS MiB | Metrics/Saver 采样峰值 | TTFT/E2E P99 ms | Metrics 资格 |
|---|---:|---:|---:|---:|---:|---:|---|
| C100/4 1 | 97.5 | 484.90 | 9.17 | 259.0 | 557/333 | 51.3/202.4 | pass |
| C100/4 2 | 97.4 | 486.50 | 7.65 | 261.8 | 489/216 | 51.9/203.3 | pass |
| C100/4 3 | 96.9 | 483.40 | 9.16 | 264.6 | 634/213 | 52.1/203.5 | pass |
| C1000/64 1 | 975.6 | 300.00 | 10.03 | 356.1 | 3751/2240 | 232.6/3382.9 | pass |
| C1000/64 2 | 972.9 | 300.00 | 10.28 | 353.2 | 4026/1968 | 408.1/3568.4 | pass |
| C1000/64 3 | 962.5 | 276.55 | 9.39 | 403.9 | 5567/2447 | 570.8/3720.8 | pass |

`pass` 对应配置的压力/执行资格，不代表理想事件吞吐无损，也不证明客户端没有尾延迟开销。
C250/4 的中间三轮虽完整结束，但其中两轮压力比例分别约 0.9492、0.9138，未稳定满足
5% 容差，因此不列为已验证边界。没有测出最大可用并发；C100 是本次确认可用的一个点。

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 100 --duration 20 --warmup 5 --chunks 4 --repetitions 3 --json
```

## 自动验证

- `uv lock --check`：通过，81 packages。
- 修改过的 Python 文件 `uv run ruff check ...`：通过。
- `git diff --check`：通过。
- `uv run pytest --cov --cov-config=tests/executor/coverage.ini -q`：**1175 passed、47 skipped**，
  426.47 秒，无 warning；执行链语句/分支综合覆盖率 **93.99%**，门槛 90%。
- 核心物理行数 **9893**，本工作区相对 HEAD 共 +14，仍低于 10000 硬门槛。
- 新回归覆盖零行初始化不生成事实、初始化失败关闭资源、统计投影数值/可用性一致、
  两级余量等待可取消和传播故障、Session 等待期间不生成启动/终态事实，以及固定事实
  在跨批次边界后的完整持久化。现有故障注入、取消、Stage Mock 和本地 E2E 随全套执行。
- 原生 Rust 未修改；真实服务、真实数据集和外部 Observation stack 的显式环境测试继续跳过。

结论：交付可复现的诊断、经过对照的计算/编码优化和两级准入保护。已验证 C100/4、
C1000/64 的这些本地负载点；**没有达到 C1000/4 的目标压力容量**，也没有测出最大稳定并发。


## 后续进程隔离试验

本页保留上述线程实现时的原始结论与门槛。独立结果进程、交接屏障修正及后续完整对照见
[独立结果进程实施与验收](result-process-isolation-2026-09-28.md)。后续结果不回填本页历史数据。
