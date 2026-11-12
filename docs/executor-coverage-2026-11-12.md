# Python 执行链覆盖率补测

2026-11-12。用户要求将此前报告的 93.65% 提高至 95% 以上。本轮不修改执行链生产代码；补充行为测试，并将 `tests/executor/coverage.ini` 的失败门槛从 90 提高至 95。

本页同时保留原开发工作区补测和更新主分支后的独立交付回归；两轮测试数分别记录，交付保留 95% 门槛及行为测试。

## 更新主分支后的交付回归

交付树基于 `00d93978`，依赖使用 `uv sync --locked --all-extras --dev` 准备。2026-11-12 20:21–20:33（Asia/Shanghai）执行 `uv run pytest --cov --cov-config=tests/executor/coverage.ini`，附加独立 coverage JSON/JUnit 输出：**3939 passed、62 skipped、2 deselected，750.59 秒，exit 0，无 warning**。489 项源码、测试、覆盖率配置与锁文件摘要在运行前后完全一致。

17 个执行链生产文件的综合覆盖率为 **97.38%**：语句 1338 / 1359（98.45%），分支 486 / 514（94.55%），综合 1824 / 1873。未改变生产文件范围、分母或排除规则；单独分支覆盖率仍低于 95%。

首次交付回归为 3832 passed、1 failed、74 skipped、2 deselected，综合覆盖率 97.22%；失败来自新虚拟环境缺少项目声明的可选 OpenTelemetry 依赖，独立复现同一导入错误。安装声明的 extras 后，相关 12 项测试在 `-W error` 下通过，再执行上述完整回归。此前一处测试文件的未使用导入也已删除，全部 65 个变动 Python 文件通过 Ruff；没有为这次失败修改生产实现或锁文件。

交付证据保存在 `.qa-evidence/long-run-delivery-2026-11-12/`：`delivery-final-full.log/xml`、`delivery-final-coverage.json`、`delivery-final-full-receipt.json` 和 `delivery-final-source-{before,after}.json`。首次失败的 `delivery-full.log/xml` 与 coverage/receipt 继续保留。

## 原开发工作区记录

原工作区最终完整回归通过：**3620 passed、51 skipped、2 deselected，无 warning**；执行链综合覆盖率 **97.38%**。运行前后 471 项源码、覆盖率配置和锁文件摘要完全一致。

## 为什么此前是 93.65%

93.65% 是指定 Python 执行链的语句与分支综合覆盖率，不是全仓所有代码的覆盖率。原门槛为 90%，因此此前运行通过了当时配置的门槛，但未达到本次要求。

此前执行了 1,300 / 1,359 条语句和 454 / 514 个分支：

```text
语句：1300 / 1359 = 95.66%
分支： 454 /  514 = 88.33%
综合：(1300 + 454) / (1359 + 514) = 93.646556%
```

未覆盖的是 59 条语句和 60 个分支，主要集中在 Chat 请求构造的非法输入、历史上下文和错误清理，以及 native start/settlement 与取消交错。

## 本轮补充

| 文件 | 新增用例 | 验证行为 |
| --- | ---: | --- |
| `tests/executor/test_chat_request_contract_edges.py` | 9 | 参数冲突与组合大小限制、画像失败的正文释放、Qwen 输入容器/实际模板/审计字段、缺少首轮用户正文 |
| `tests/executor/test_chat_content_edges.py` | 22 | 非法消息/角色/模板参数、未知历史模式、缺失 live continuation、不同 tokenizer 的画像语义、多模态系统内容和 tool arguments 深拷贝 |
| `tests/executor/test_runtime_lifecycle_edges.py` | 7 | 重复取消、start/settlement 等待、release/close exactly once、后台清理故障、worker 信号在绑定前后的两种回调交错 |

异常清理测试保留 traceback，再关闭真实 BlobStore，避免依赖垃圾回收掩盖 mmap 引用泄漏。独立复核在隔离副本/进程内删除 release、取消转发或重复应用守卫，确认测试能捕获对应回归；生产文件未改。

完整回归还揭示了旧质量检查测试的收尾等待条件缺口：它只等 receiver 退出，实际 owner 释放要求 sender 与 receiver 均结束。固定交错实验验证了 sender 仍活跃时保留 owner 的正确行为。该测试现在仅在故障阶段使用缩短的关停期限，finally 恢复正常期限并等待两个线程退出；没有修改生产资源释放逻辑。

另一项固定交错实验确认了现有边界：若子进程存活超过 receiver 的有限回收等待、两个 IPC 线程已经退出，子进程随后退出时仍可能保留 owner 与 `cleanup_pending`。本轮修正测试清理不代表扩展了这一超期后的自动回收保证。

补测与基线使用相同的 17 个生产文件、1,359 条语句、514 个分支和原有排除项，没有改变统计范围、公式或分母。已实测新增命中 38 条语句、32 个分支。

## 验证记录

正式命令为 `uv run pytest --cov --cov-config=tests/executor/coverage.ini`，附加 JSON/JUnit 报告选项与独立的 `COVERAGE_FILE`，不更改测试选择或覆盖率规则。最终运行于 2026-11-12 19:09–19:22（Asia/Shanghai），**3620 passed、51 skipped、2 deselected，721.27 秒，exit 0**；JUnit failures/errors 均为 0，无 warning。

| 统计项 | 原结果 | 最终结果 |
| --- | ---: | ---: |
| 语句覆盖 | 1300 / 1359，95.66% | 1338 / 1359，98.45% |
| 分支覆盖 | 454 / 514，88.33% | 486 / 514，94.55% |
| 语句与分支综合覆盖 | 1754 / 1873，93.65% | 1824 / 1873，**97.38%** |

本次超过 95% 的是用户所指的综合覆盖率；单独分支覆盖率仍为 94.55%。17 个覆盖范围内生产文件的摘要与原 93.65% 报告对应版本相同，覆盖率分母和排除项逐文件一致。

最终证据为 `full-verified.log/xml`、`verified.json`、`verified.coverage`、`full-verified-receipt.json` 及 `source-{before,after}-verified.json`。471 项运行前后摘要无变化，包括所有生产/测试 Python 文件、覆盖率配置和 `uv.lock`。

- `uv lock --check` 通过。
- 最终新增用例：`pytest ... -W error`，38 passed，0.58 秒；Ruff 通过。
- 首次全仓运行：综合覆盖率 **97.38%**，但 **2 failed、3614 passed、51 skipped、2 deselected**，不能标为全套通过。运行中其他任务修改了 prefix-cache 测试与 Saver；当前两个失败用例已一次复验通过。旧失败时的具体 writer 锁状态未保留，不追认唯一根因。
- 第二次完整运行：源码前后摘要稳定，综合覆盖率仍为 **97.38%**；**1 failed、3619 passed、51 skipped、2 deselected**。失败来自上述旧质量检查测试的收尾等待条件。修正后该文件 **34 passed，11.89 秒，`-W error`**；原失败日志继续保留。
- 单独执行 Executor 目录：718 个测试通过，但该测试子集的覆盖率为 93.91%，低于全仓验收门槛，命令 exit 1；保留为诊断记录。执行链还由 corpus/pipeline/runtime 等目录的测试覆盖，正式验收命令始终执行全仓测试。

证据目录：`.qa-evidence/coverage-95-2026-11-12/`。`before.json` 保存原 93.65% 基线；`full-suite.log/xml` 与 `final.json` 保存首轮失败回归，`full-current.log/xml` 与 `current.json` 保存第二次运行；`executor-final.log/json/xml` 保存子集诊断；`new-tests-final.log/xml` 保存最终 38 例；`quality-teardown-fixed.log/xml` 保存质量检查测试修正后的结果；`review.md`、`prefix-current-diagnostic/` 和 `diagnose-quality-*.log` 保存复核及失败诊断。原始失败证据未覆盖。

本轮补测未重新执行 Rust 或真实服务性能验证，因为相对此前实施阶段，执行链生产实现与原生扩展没有变更；本报告不增加真实模型质量或长稳验收结论。记录时尚未 commit/push。
