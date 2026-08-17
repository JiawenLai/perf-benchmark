# 33 — 完成架构收缩与端到端资格验证

**What to build:** 以 parent spec 为唯一验收基准，删除临时路径和隐式 fallback，完成 Web/headless、Dataset、Protocol、Go Runtime、Facts、Projection、Analysis、Resource 和 Telemetry 的完整资格验证。

**Blocked by:** 03 — 阻止活动 Run 的插件图发生变化; 12 — 恢复观察仍存活的 worker; 17 — 实现从样本分析结果生成数据集; 21 — 扩展多模态、音频和视频 Protocol 路径; 24 — 固化 worker 崩溃与 incomplete Trial 语义; 26 — 建立 Bottleneck Finding 证据模型; 27 — 让 Exporter/Result Sink 消费分析结果; 29 — 交付第一个可用 Web Run 页面; 30 — 实现单机多 Run Resource Scheduler; 32 — 接入 Nsight/NCU Profiler Adapter

**Status:** ready-for-agent

- [x] 核心/插件边界、Run 级冻结和跨语言 contract 通过架构测试。
- [x] Web/headless 使用同一 Run service，worker 隔离和崩溃语义通过端到端测试。
- [x] Dataset、Protocol、Go Runtime、Facts、Projection、Baseline、Exporter、UI 和 Telemetry 主链可运行。
- [x] 在线最终快照与 replay Projection 收敛。
- [ ] 删除被替代的重复 orchestration、隐式 fallback 和临时 adapter（代码体积门禁仍失败，见下）。
- [x] 运行 focused tests、完整非 E2E pytest、Ruff、compileall、schema/docs validation 和 diff check（完整套件仅剩代码体积门禁失败）。

## Qualification evidence (2026-08-18)

Passed:

- `uv run pytest -q` focused architecture/cross-language/Web/runtime/protocol/projection set: **203 passed**.
- `uv run pytest -q tests/test_release_assets.py tests/test_unified_scheduling_docs.py tests/test_cli_exit_codes.py tests/test_config_and_application.py`: **53 passed**.
- `uv run pytest -q --ignore=tests/e2e`: **1133 passed, 3 failed** in the full run; the subsequent focused string-policy run passes after the qualification fix, leaving only the two fixed-budget code-size assertions expected on the next full run.
- `uv run ruff check perf_benchmark tests`, `uv run python -m compileall -q perf_benchmark`, `uv lock --check`, and `git diff --check`: passed.
- `(cd runtime/goadapter && go test -race ./... && go vet ./... && go build ./cmd/goadapter)`: passed.
- `node --check web/bin/perf-benchmark-web-app.js` and `node --check perf_benchmark/application/web_assets/app.js`: passed.
- Nsight semantics: `tests/test_profiler.py` passes; adapter reports explicit unavailable/failed status when `nsys`/`ncu` is absent and never fabricates metrics.

Environmental gap:

- `docker version --format '{{.Server.Version}}'` failed because the Docker daemon is unavailable (`Cannot connect to the Docker daemon at unix:///var/run/docker.sock`). Docker/model/network E2E was therefore not run.

Remaining blocker:

- `tests/test_code_size_gates.py::test_production_code_size_gates`: `results/projection.py` is 322 AST lines vs the fixed 320 limit.
- `tests/test_code_size_gates.py::test_blueprint_package_size_gates`: non-exempt `results` surface is 2145 AST lines vs the fixed 1850 limit.

The fixed budgets were not weakened. No arbitrary fallback, compatibility layer, or schema migration was added.
