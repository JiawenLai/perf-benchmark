# React 压测工作台

工作台读取 ResultReader 已提交结果；Grafana 保留服务、GPU、Trace、日志、profiling 和 Nsight 诊断。React 页面不重新计算正式统计。

标准 Docker 部署统一使用 `http://127.0.0.1:8088/#/runs`：工作台内切换“测试结果”与 “监控与排查”，诊断页通过同源 `/grafana/` iframe 承载，登录和内部下钻保持在当前页面。

## 本地启动

源码开发先构建静态资源：

```bash
cd frontend
npm ci --omit=peer
npm run build
cd ..
uv run perf-benchmark results serve --root /absolute/results \
  --host 127.0.0.1 --port 8088
```

打开 `http://127.0.0.1:8088/#/runs`。只读浏览不需要 config-root 或诊断平台。已安装的正式 wheel/sdist 包含静态资源，不需要 Node 或浏览器联网加载 CDN。

如需本服务选择已有 YAML 并启动 CLI 子进程，显式增加 `--config-root /absolute/configs`，确保服务拥有结果根的写权限、相同数据集和 tokenizer。进程句柄不是 Run ID；建库后 jobs 提供已确认的 Run ID。取消发送 SIGINT 并等待收尾；关闭网页不取消 Run，关闭控制服务会取消自己持有的进程并等待清理，重启不接管旧 PID。

开发热更新使用 `npm run dev`，Vite 将 `/api` 代理到 8088 并保留 Host，与同源校验一致。不能通过放开 CORS/Origin 调试控制 POST。
本地 `--grafana-url` 可显式配置浏览器可达的独立 Grafana 地址及其子路径；内嵌要求该 Grafana 允许 iframe 且认证 Cookie 可在页面中使用。标准部署使用下文的同源网关管理这些条件。

## 页面操作与数据语义

- 「测试记录」列出已有测试，可按名称、任务编号和状态筛选。选择测试名称进入结果，点击「查看请求明细」查看单个请求。汇总长期保留，请求明细保留七天。
- 一次「测试任务」（Run）可包含多个「测试轮次」（Trial），每轮对应一组负载设置或一次重复测试。「测试结果」按所选轮次和统计范围展示指标。TTFT 为首个输出耗时，TPOT 为每 token 输出耗时，E2E 为请求总耗时；页面提供解释和原始数据入口。
- 可以在趋势图中拖选时段，最多同时查看六个指标。每十秒汇总一个数据点；拖选仅改变趋势图时段，不重算下方正式汇总。手动时间筛选使用毫秒时间戳，结束时间可填 `now`。
- 一个「请求」（Turn）可以有多条「执行记录」（Attempt），重试会增加记录。请求页默认每页 50 条、最大 1,000 条；精确请求/会话 ID 和跳过条数位于高级筛选。身份、来源、精确计时和计算规则可在详情中展开，跨页缺失的等待时间不补零。
- 「结果对比」选择基准与待比较结果。在任务结果页点击「与其他测试比较」可自动带入基准；任务编号可从另一结果页复制。未设退化上限只展示差异；负载证据未满足要求时，不据此判定服务容量。比例显示为百分数，原始比较数据保留在高级详情。
- 「监控与排查」提供已采集的 CPU、内存、GPU、请求链路、日志与性能分析，由 Grafana 在同页承载。首次打开使用管理员提供的 Grafana 账号登录；未配置采集的项目会无数据。请求详情的「查看请求链路」「查看本次执行链路」携带真实身份和时段，返回后卸载 iframe。客户端链路不代表已经取得服务端处理证据。

API 字段和参数仍使用 Run/Trial/Turn/Attempt、metric、window 等技术标识；页面中文只负责解释用途，不改变身份、统计范围、公式或可用性。列表 total 和本页在同一事务读取，不承诺运行中跨页数据冻结。原始值与错误信息可通过提示或高级详情核对。

活动页面按5秒更新，只读可见区域；请求并发最多4，不累积刷新批次。隐藏tab暂停刷新，终态重取可见数据后停止周期刷新，仍可手动刷新。服务端读取仍是4活动/最多32总pending，503按Retry-After退避。

summary永久；SQLite与完整Parquet details从Run.finished_at起保留七天。410/detail_expired撤下旧详情，汇总/趋势/比较仍可用。404源缺失、409身份改变或重复ID分别报错，不能改读其他文件掩盖。超过10,000曲线点要求缩短时段/选择Trial，不静默截断或抽样。无明细/分布时不能通过前端恢复任意CDF。

## Docker与协调目录

标准 `results` 容器只读挂载正式结果卷，仅对 Docker 网络监听 `8088`。Nginx `workbench` 容器发布 `127.0.0.1:${WORKBENCH_PORT:-8088}`，`/` 转给 `results:8088`，`/grafana/` 原样转给 `observation:3000`，保留 Host/Origin 和 Grafana Live WebSocket。Benchmark 和 results 共享独立 `result-coordination` 卷，用于 writer/reader 租约及清理互斥；协调文件不是正式结果。所有读取、writer 与 cleanup 须使用同一协调根和一致的规范化结果路径，保证活跃租约阻止删除。

本机进程使用相同用户缓存下的`perf-benchmark/result-sealing`。跨用户/容器启动时须保持共享协调目录，不能仅复制活动SQLite。正式格式、七天期限、源身份校验和原子封存不受协调文件位置影响。

复制 `deploy/.env.example` 为 `deploy/.env`，设置 Grafana 密码后依次执行 `bash deploy/observation/deploy.sh up`、`bash deploy/benchmark/deploy.sh up`。`WORKBENCH_PUBLIC_URL` 是唯一浏览器公开 origin，默认 `http://127.0.0.1:8088`；改 `WORKBENCH_PORT` 时同步改公开 URL。该 URL 只允许 HTTP(S) origin 或根 `/`，拒绝非根路径、凭据、query 和 fragment。容器 DNS 不是浏览器地址。

远程访问使用 SSH 隧道或 HTTPS 反向代理到宿主机 loopback 端口。外层代理必须保留工作台 `/` 与 Grafana `/grafana/` 路径，并转发原始 Host、Origin、`X-Forwarded-Proto` 和 WebSocket Upgrade。标准网关不支持工作台 `/bench/` 这类子路径。

Grafana 设置 `root_url=<公开 origin>/grafana/`、`serve_from_sub_path=true`、`allow_embedding=true`，保留原账号登录，不启用 anonymous 或放宽 Cookie SameSite。网关返回 `X-Frame-Options: SAMEORIGIN` 与 `frame-ancestors 'self'`，只允许同源工作台内嵌。固定看板的顶层静态导航使用 `/grafana` 前缀，表格与字段数据链接保留原始表达式，由 Grafana 原生处理子路径；所有固定导航保持在 iframe 内。查询和测量设置不变，不增加工作台回链或新标签页。Grafana 3000 只对 Docker 网络开放，管理员也从统一 `/grafana/` 入口登录。

## 构建、分发和验证

```bash
sh scripts/build-release.sh --out-dir dist
uv lock --check
uv run pytest
cd frontend
npm run typecheck
npm test
npm run format:check
npm run test:e2e
```

Playwright测试连接真实aiohttp和保留于`/tmp/perf-query-optimization-20261012`的冻结SQLite/Parquet；需先安装其匹配的Chromium。可用`PLAYWRIGHT_CHROMIUM_EXECUTABLE`选择已验证的同版本浏览器二进制。CI纯组件测试不依赖该本机冻结目录，真实浏览器验收单独记录。

前端发布先锁定安装及build，maturin将静态产物纳入wheel/sdist；安装后从包路径服务，不依赖源码目录。Docker构建有独立Node阶段，运行镜像无Node/npm。

冻结查询复测沿用`benchmarks/query_reader_optimization.py`与`middle_page_optimization.py`及既有reference。发压干扰使用`benchmarks/observation.py --workbench --baseline <e54d5354快照> --output <新报告>`；原Grafana候选和所有guard保留，新增工作台有界HTTP请求轨迹。读库、浏览器渲染、模型服务容量与真实GPU/Trace诊断是不同验证范围。

本次实现、冻结数据复测、分发与部署验证及未通过项见 [验收记录](react-workbench-validation-2026-10-12.md)。Trace 全采样时间线覆盖需要真实 Tempo 查询后端；仅启动接收 OTLP 的 fixture 不满足该前置条件。

真实 Tempo 覆盖已在 [2026-10-13 续查](react-workbench-followup-2026-10-13.md) 补齐。直接运行全采样 benchmark 可用 `--otlp-endpoint http://127.0.0.1:4318` 选择真实 OTLP 后端；时间线仍从 results 的默认 Tempo `http://127.0.0.1:3200` 查询。该参数只用于 benchmark 验证，实际 Run 继续使用既有 observation 配置。

[同页动态端到端验证](single-page-workbench-e2e-2026-10-13.md)覆盖用户授权的 Mock OpenAI、生产 CLI 与正式 SQLite/Parquet、页面启动/运行中刷新/比较/取消，以及真实 Tempo 客户端 Span。Turn/Attempt Trace 使用 Grafana 原生 `schemaVersion=1&panes` 状态，显式时间筛选写入 pane.range；没有已提交有效点的指标显示空状态和原不可用原因。
