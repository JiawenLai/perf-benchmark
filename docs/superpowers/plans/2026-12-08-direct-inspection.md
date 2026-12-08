# OpenQA 直连与响应检查实施计划

目标是让 OpenQA 直连 Router，测试任务自行管理正文、判定与清理。沿用原生 QualityBody、有界后台发送、SQLite Saver 和独立 Judge。以用户给出的 Executor → Saver → Inspector 方案为准。

## 约束与验收
- [x] 在 tests/e2e/test_response_inspector.py 先验证直连 SSE、非流式、取消、Judge 失败与队列溢出，再修改 pipeline/coordinator.py 与 pipeline/results/inspection.py 注入 QualityCapture。关闭时不创建采集资源。
- [x] 在 tests/saver/test_response_body_store.py 验证私有接收、写入失败与恢复。SQLite Saver 只在 Run 目录内创建 response-bodies。复用正式事务回执，自动判定提交后才删除，其他正文保留。
- [x] 在 tests/pipeline/test_response_inspector_lifecycle.py 验证句柄只在后台读取、容量包括在途项、超时释放。未检查原因随 Attempt 提交，tests/saver/test_inspection_results.py 验证 SQLite 和封存后的覆盖率一致。
- [x] 更新工作台和 examples/response-inspector.yaml。任务删除测试应清除正文、保护其他任务，并验证下载不暴露正文。
- [x] 本地联跑通过后，用相同 OpenQA 负载做三对交错对照，保留每次 ITL、尾延迟、吞吐、客户端开销及覆盖率。执行锁文件、回归和 Executor 覆盖率检查。

已复查取消期间的在途写入、容量拒收、重复回执、低置信度正文及目录越界。另覆盖工具调用、缺少终止标记、工作台跳过私有目录和增量读取。见[配置与保留规则](../../../examples/response-inspector.md)和[本机对照报告](../../openqa-inspector-benchmark-2026-12-08.md)。
