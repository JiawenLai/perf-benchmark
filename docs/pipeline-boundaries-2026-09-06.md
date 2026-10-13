# Pipeline / Plugin 边界收口（2026-09-06）

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

后续状态：本文保留修复前的原始判定。其 baseline → on TTFT 不确定项已通过 HTTP 连接复用修复及新的固定 15 轮对照消除，见 [连接复用修复报告](observation-connection-reuse-2026-09-06.md)。

本次收口三处实际耦合：Observation 直接持有异步 writer，公共调度策略按模式名称分支，
增量读取消费者依赖 SQLite 表名和列字典。八个 Stage、计时边界、统计公式、队列容量和事务语义不变。

## 责任与替换路径

| 边界 | Host 保持的责任 | 扩展入口 |
| --- | --- | --- |
| Metrics / Saver 诊断 | writer 生命周期、队列、处理和提交 | `enable_diagnostics()` 返回 `DiagnosticSource`；Observation 只调用回调取得冻结 `WriterSnapshot` |
| Run 观察锚点 | Saver snapshot 与可靠提交 | `write_run_measurement()` + `flush()`，Observation 不调用 writer |
| Scheduler 策略 | 绝对时钟、gate、worker、drain | Plugin 实现 `create_strategy()`；显式选择 `reuse_session_arrival`，或自行实现完整 `schedule()` |
| 增量结果 | 后端事务、版本和分页一致性 | `ResultChange.record: ResultRecord`，显式 Run/Trial 身份；消费者按公共记录类型分派 |

公共结果契约复用 Saver 的九种不可变记录，不再维护一套只供 Observer 使用的数据库行字典。
Session/Turn/Attempt 的计算结果和存储结果共用身份字段定义，通过 measurement / metric 类型参数
区分计算值与冻结快照；没有重复构造请求事实或改变 Metrics 的所有权。
`RequestSnapshot`、`TurnSnapshot`、`SessionSnapshot` 和 `ScalarMetricRecord` 明确嵌套字段。
SQLite 内部表名、JOIN 与 JSON 解码全部留在 SQLite Plugin；公共记录不包含正文或凭据。

`WriterSnapshot` 是低频诊断样本，不是事务一致的业务事实。关闭 Observation 时不启用诊断计时。
公开增量结果仍取自同一个已提交快照，批量主键查询和 SQL 参数上限保持不变；释放读事务后才解码。

## 行为验证

- 全量（含 Observation extra）：568 passed / 13 skipped，无 warning。
- Pyrefly：0 errors；Ruff、`uv lock --check`、`git diff --check` 通过。
- 九类增量记录在真实子进程观察 E2E 中全部覆盖，包括失败、重试和取消；嵌套计时快照不可修改。
- 测试替换 Saver 的公开 Reader 可以驱动观察器 HTTP 指标；使用自定义 E2E 指标值验证 Observer 不重算公式。
  此替换测试在同进程中运行 `serve()`，子进程隔离由独立 E2E 覆盖，不声称验证了第三方安装包加载。
- 不提供 writer 属性的测试 Sink 可以启动 Observation Host 并生成两个 Host 的诊断样本。
- 陌生 mode 名称不影响 arrival reuse；自定义 Scheduler 的策略工厂与 Session admission 行为被实际调用。
- 核心生产代码 9,000 / 9,000 物理行，已到硬门槛；没有提高门槛或将公共代码移出统计范围。

真实 Ollama 流式 / 非流式 E2E：2 passed（另 2 项 mock 测试未重复执行）。

## C1000 性能对照

范围为 C1000、64 chunks、20 events/s、5 s warmup、20 s measurement 的完整执行路径。
这次只复核该场景，不将结果外推到长输出或整个历史负载矩阵。
基线为改造前的 `c2c3037` 生产代码快照；两版 harness 仅有诊断回调与显式 arrival reuse 两处 API
调用差异，负载与计时逻辑一致。Go fixture 必须逐字节相同，比较脚本会校验。

首次 5 轮的两组基线比较因 TTFT 区间跨门槛而不确定；按预先说明的规则固定补 10 轮，
合并全部 15 轮 / 45 次运行。保留首次分析，不剔除任何样本，不继续追加到通过为止。
配对中位数 bootstrap 使用原来的 2,000 次重采样；吞吐退化门槛 1%，TTFT / E2E 退化门槛 2%。

| 比较 | TTFT P99 配对变化中位数 | 95% bootstrap 区间 | 结论 |
| --- | ---: | ---: | --- |
| 基线 → 改造后关闭 Observation | −1.278% | [−2.189%, +1.223%] | 通过 |
| 基线 → 改造后开启 Observation | −1.053% | [−4.393%, +2.105%] | **不确定：区间跨过 +2% 门槛** |
| 改造后关闭 → 开启 Observation | −0.318% | [−2.253%, +1.425%] | 通过 |

45 次运行的吞吐均为 300 requests/s；三组 E2E 配对区间均位于 2% 门槛以内。
最高 loop lag P99 为 6.062 ms（门槛 10 ms）；没有准确性错误、失败、取消、decoder/writer 故障、
观察器降级或负载有效性失败。单轮最大 TTFT 增幅依次为 8.99%、10.55%、7.74%，全部保留，
未将这些波动归因到未经证实的系统原因。

Host + Executor CPU seconds 的跨轮中位数依次为 10.486 / 10.443 / 10.569；这是该字段定义的
进程 CPU 消耗，不包含观察子进程，不声称代表完整观察平台开销。各进程诊断保留在原始记录中。

**功能和边界验证通过；相对旧基线开启 Observation 的 TTFT 性能验收仍不确定，不能声称全部性能通过。**

原始结果：[45 次完整记录与比较](../benchmarks/reports/pipeline-boundaries-c2c3037.json.gz)。
文件 SHA-256：`4d573fe4ef3772e026a07bd47a7d766016e5aa934af9e1c0bc23a8de3018080f`。
基线 / 候选 harness SHA-256 分别为
`21d10db9c6372fc918a2dff7ce4b1e18456e64614b7612a950576756ea7b7b69` /
`e780b6bf8fc0ce6999863d4dd0f2063a52e23536049c8b5ea38affc0f1690f35`。
公共 Go fixture SHA-256：`e21d247072b977ed3526e9fdee8d7118f4ed4cb77d21f745c65011ffad871bf5`。

复现命令（baseline 目录须包含上述改造前代码及匹配 fixture）：

```bash
uv run --extra observation python benchmarks/observation.py --baseline /path/to/baseline --output /tmp/initial.json --concurrency 1000 --chunks 64 --rounds 5
uv run --extra observation python benchmarks/observation.py --baseline /path/to/baseline --output /tmp/supplement.json --concurrency 1000 --chunks 64 --rounds 10 --round-offset 5
```

第二条命令仅在首次结果不确定时执行；最终将两个文件的 `rounds` 合并，交给同一 `compare()` 计算，
不能把后十轮单独的统计替代合并结果。对照期间停止这套六服务 Compose 平台，结束后恢复。


平台恢复验证：六个服务 readiness 均返回 200；显式 Alloy 集成测试 2 passed（10.72 s），无测试 warning。
临时 engine targets 已恢复为空。代码与报告未 commit / push。
