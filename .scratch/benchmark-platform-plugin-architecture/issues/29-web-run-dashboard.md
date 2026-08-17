# 29 — 交付第一个可用 Web Run 页面

**What to build:** 通过一行命令启动 Web 页面，完成 Run 配置、创建、实时观察、最终指标和历史结果查看。

**Blocked by:** 23 — 让 Online Projection 与 replay Projection 收敛; 25 — 实现第一条 Baseline Analyzer 垂直链路; 28 — 建立 UI Host 与已安装 UI 插件 roster

**Status:** completed

- [x] `npx` CLI 能启动本地 Web control plane。
- [x] 页面可配置 Profile、Dataset、Protocol、Runtime 和结果插件。
- [x] 页面通过 SSE 显示 Run/Trial 状态、Online Projection 和诊断。
- [x] 页面能查看 replay Projection、Baseline finding 和 Export 入口。
- [x] 浏览器操作不进入 worker 的 measured event loop。

## Evidence

- `web/package.json` 提供 `perf-benchmark-web-app` npx bin，转发到 `perf-benchmark web`。
- Web Run 预分配 canonical Run ID，并由独立 Python 子进程执行共享 `run_benchmark` 服务。
- SSE 从 canonical SQLite Run/Trial、metric point 和 diagnostic 事实生成页面快照；Baseline 与
  HTML/CSV/XLSX Export 复用既有 analyzer/exporter。
- `uv run pytest -q tests/test_web_dashboard.py tests/test_cli_exit_codes.py tests/test_bottleneck_findings.py`
  通过（35 passed）；Ruff、compileall、Node syntax 和浏览器桌面/移动 QA 通过。
