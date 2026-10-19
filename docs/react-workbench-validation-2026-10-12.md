# React + Plotly 工作台实现与验收记录

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

对应方案：`react-workbench-implementation-plan-2026-10-12.md`。生产基线 `e54d5354`，本次改动保留在工作区，未 commit/push。

Request ID: `baeac7c8-63fc-49de-b934-38029d34780f`。

2026-10-13 续查见 [真实 Tempo、TTFT 与 Docker 诊断](react-workbench-followup-2026-10-13.md)：已补齐真实 Tempo 输出覆盖验证；本记录的原失败证据与七个正式性能未定项继续保留。

## 实现与责任边界

- `frontend/`：React、TypeScript、Vite、Router、TanStack Query 和本地 Plotly basic bundle，依赖精确锁定。Runs、Run、Requests/Attempt、Compare、可选 Control 五个页面完整接入现有 API。
- `app/results/web.py`：固定包内静态目录、工作台能力信息；不增加 Node 运行服务。静态 hash 资源 immutable，入口/API/error no-store；拒绝资源文件及静态目录符号链接。
- `app/results/http.py` / `app/main.py`：复用 aiohttp、原有四个 Reader 槽位与最多 32 总 pending，增加浏览器可达的 Grafana URL。
- `app/control.py`：复用已有 YAML 子进程和 SIGINT。进程句柄与 SQLite 中的正式 Run ID 分开，单个身份暂不可读不隐藏控制句柄。
- `deploy/observation/workbench_links.py`：用结构化 JSON 加入固定看板回链，保留现有 Prometheus/Tempo/Loki/Pyroscope 面板和 datasource UID；没有另建 Grafana 替代平台。
- release script、maturin include、CI 与 Docker Node 构建阶段纳入静态资源。运行镜像和已安装 wheel 无 Node/CDN 依赖。

React 只绘制后端数值、保留单位/来源/公式/窗口/样本与 unavailable reason，不计算 P99、throughput、total 或比较结论。纳秒保持十进制字符串。图表框选按 UTC 转换；Grafana 可按浏览器时区显示同一绝对区间。本地 PNG 导出保留，工具栏没有云端分享上传入口。

默认 50、最大 1,000 条请求页；服务端排序和同一事务的精确 total 未变。请求页最多保留四页、Attempt 两页；明细 404/409/410 撤销整个 Run 的明细缓存及在途查询，永久汇总仍可读。比较响应、错误、pending 绑定完整 URL 身份，旧响应不能覆盖另一组比较。

五秒可见查询批次最多四个浏览器请求，结束后再计时；隐藏页暂停。终态先完成旧批次，再重取全部可见数据并停止周期刷新。曲线分组使用线性遍历，原始数组不交给 Plotly 修改；数值表展开后才挂载。

## 只读部署中的必要协调修正

原读者租约写在 SQLite 邻接目录，与 results 容器只读正式结果卷冲突。本次仅把 access/seal locks 和 reader leases 移到既有 result-sealing 协调根的独立目录。

Benchmark、reader、cleanup 必须共享协调根并采用相同规范化结果路径。Compose 为两个容器挂载独立 `result-coordination` 卷，正式结果仍只读。没有旧租约 fallback 或 migration；切换时一起更新 reader/writer/cleanup。

SQLite schema、Parquet 格式、同源校验、原子封存、`Run.finished_at + 7 days` 和永久 summary 保持。活跃租约依然阻止清理。`SQLiteSaver` 请求查询与 `parquet_reader.py` 未改变，不增加索引、重封存或第二套正式事实。

## 行为、浏览器及分发

| 验证 | 结果 |
|---|---|
| `uv lock --check` | 通过 |
| 修复后的完整 `uv run pytest` | **1336 passed、47 skipped，326.63 s，无 warning** |
| 前端 Vitest | **10 passed** |
| TypeScript / production build / Prettier / Ruff / diff whitespace | 通过；交付前 typecheck、10 个前端测试、格式与 lint 再核对通过 |
| 核心行数 | **10,144，相对 HEAD +0**；8,500 预警、10,200 硬门槛不变 |
| 真实 CLI 控制 | 本地 aiohttp 模型 fixture；实际建库、正式 Run ID、SIGINT、进程退出及 cancelled 结果通过 |
| 实际 Grafana 双向导航 | 固定 Grafana **11.6.11** 实例；Run deep link 与工作台回链通过 |
| 只读 Docker | 同一冻结数据的入口/metadata/Runs/metrics/百万首中末页通过 4 s HTTP 超时；另一容器 cleanup 返回 `reader_active` |
| wheel / sdist | 包内五个静态文件；源码目录之外实际安装并提供入口和全部资源 |

最终分发证据为 `benchmarks/reports/workbench-package-final-2026-10-12.json.gz`：wheel、sdist 与工作区五个静态文件逐字节一致；安装包内实际 HTTP 入口和四个资源均 200，缓存策略符合约定。较早版本报告仍保留，不替代最新交付验证。

浏览器连接真实 aiohttp + 冻结 SQLite/Parquet，覆盖精确首/中/末页、Turn 与全部 Attempt、六图数值、比较与返回导航、慢响应、过期详情撤下、终态刷新、子路径、PNG、实际 CLI 启动/取消。故障注入只用于 UI 状态边界，不当作真实服务/GPU 证据。

五分钟轮询只把 Run lifecycle 响应状态注入为 running，再切 terminal；图表和指标仍来自真实冻结结果。已完成一轮的峰值请求数为 4、六个 Plotly 实例、九个实际 API 点恒定，热身后 GC heap 约 12–13 MB、DOM 数稳定。此证据只覆盖五分钟与反复导航，不能宣称多小时无泄漏，也不代替 live serving/backfill 验证。交付版本 8 passed、1 skipped（独立固定 Grafana 前置条件）；此前已独立验证 Grafana 11.6.11。日志在 `workbench-browser-delivery-2026-10-12.log.gz`，本次五分钟 611 次 API、378,057 bytes 的 series 响应、热身后 DOM 7,687、最终 GC heap 12,876,788 bytes。

## 冻结数据复测

数据根 `/tmp/perf-query-optimization-20261012`，varied-100000、edges-64、standard-1000000，共 **72 个 SQLite/Parquet 文件**。使用原 `frozen-inventory.json` 与已有 Reader/middle references，不重生成、不加索引、不重封存。

最终采用两个独立进程块，每块每方案三次，顺序 baseline→candidate、candidate→baseline；全部 **65 个通用读取结果和 14 个中间页边界结果** fingerprint 与原 reference 一致，72 文件 SHA-256 不变，HTTP 固定 **4 s** 门槛通过。

| 百万级完整 Reader，六样本中位数 | Git 基线 | 当前工作区 |
|---|---:|---:|
| 首页 | 18.200 ms | 18.086 ms |
| 中间页 offset=500000 | 191.283 ms | 190.672 ms |
| 末页 | 17.251 ms | 17.396 ms |

SQL 与公式没有改动，不把这种小幅波动称为新的查询优化收益。独立进程没有主动清 OS cache，不能把结果当冷盘延迟。原始报告在 `benchmarks/reports/workbench-query_reader_optimization-{baseline,after}-{a,b}-2026-10-12.json.gz` 和对应 `middle_page_optimization` 八个报告中。

## 发压干扰

原 Go fixture、原请求/计时链、warmup=5 s、duration=20 s、rate=20、每形状五轮配对，顺序轮换四个模式：none、basic、原 Grafana dashboard、workbench。旧模式执行于真实 Git 基线；workbench 执行于本次工作区。原 Grafana 请求负载没有削减，新增模式按工作台四槽/六图/五秒轨迹读取并保留 timeline 覆盖查询。

验收逻辑逐 AST 核对与 HEAD 一致：throughput 配对中位变化 ≥ −1%，TTFT/E2E P99 ≤ +2%，loop lag P99 ≤10 ms，在途 ≥95% 并发；writer、accuracy、刷新、degraded、服务写入增长与 Trace 全采样输出覆盖 guard 保留。bootstrap 区间跨门槛或无效样本仍判 `inconclusive`，保留所有轮次。

C32 / 64 chunks 的先行五轮探测六组配对均 passed，仅作为先行证据。首次完整矩阵 120 次测量中，36 组比较为 28 passed、8 TTFT bootstrap 区间跨原门槛而 inconclusive，保留于 `workbench-interference-five-pairs-2026-10-12.json.gz`。随后按预定范围给 C32/256 chunks、C1000/64 和 256 chunks 各追加五轮；所有首轮及补测样本合并，共 **180 次测量**。三个形状使用十轮，其余仍使用首次五轮；到十轮停止，不继续采样追求通过。

最终 **所有 180 次 guard 均通过**，同一 native/Go fixture SHA、每模式固定 source SHA；原 `guard_errors` 与 `compare` 的 AST 再次确认与 HEAD 一致。36 组比较为 **29 passed、7 inconclusive、0 regression**。各比较吞吐配对中位变化均为 0%，TTFT 配对中位最大 +1.378624%、E2E 最大 +0.023813%，均在原中位门槛内；但七组 TTFT bootstrap 区间仍跨 +2%，**不能宣称整套性能验收通过或零干扰**。

工作台相对三种既有模式的 18 组比较中，14 passed、4 inconclusive。四个未定项如下（数值均为百分比变化）：

| C / chunks | 参考模式 → workbench | 配对数 | TTFT 中位变化 | bootstrap 95% 区间 | 判定 |
|---|---|---:|---:|---|---|
| 1000 / 64 | none | 10 | +0.56730% | −1.53482% 至 +6.14742% | inconclusive |
| 1000 / 64 | basic | 10 | +0.20060% | −1.68897% 至 +2.21954% | inconclusive |
| 1000 / 64 | dashboard | 10 | −0.61785% | −4.57607% 至 +4.52608% | inconclusive |
| 1000 / 256 | dashboard | 10 | +1.37862% | −0.73895% 至 +2.55098% | inconclusive |

另三组为 C1000/64 的 none→dashboard、basic→dashboard，以及 C1000/256 的 none→basic，均属 TTFT 区间跨门槛。完整结果见 `workbench-interference-combined-2026-10-12.json.gz`；追加原报告为 `workbench-interference-extra-c32-long-2026-10-12.json.gz` 与 `workbench-interference-extra-c1000-2026-10-12.json.gz`。没有删去异常轮次、只采纳补测结果或改 bootstrap 算法。

工作台模式资源实测如下。CPU 与 RSS 为各形状样本中位数；queue 为全部该形状工作台样本峰值，单位是记录数。

| C / chunks | `client_cpu_seconds` | 客户端 RSS 高水位 MiB | results CPU s | results RSS 高水位 MiB | metrics / saver queue 峰值 |
|---|---:|---:|---:|---:|---:|
| 32 / 64 | 1.335 | 210.828 | 2.809 | 106.797 | 352 / 278 |
| 32 / 256 | 0.971 | 206.594 | 2.653 | 106.242 | 352 / 353 |
| 256 / 64 | 4.386 | 261.844 | 2.864 | 108.344 | 2504 / 1074 |
| 256 / 256 | 3.078 | 251.281 | 3.234 | 107.672 | 2326 / 774 |
| 1000 / 64 | 10.858 | 395.883 | 3.680 | 109.484 | 4753 / 3580 |
| 1000 / 256 | 6.534 | 373.914 | 3.607 | 109.148 | 7472 / 2968 |

results CPU 计时从 HTTP 已监听、输出 ready 之前开始，到 cleanup 完成为止，不包含模块导入和 AppRunner 初始化；相应平均占用约 0.102–0.135 核。RSS 高水位取整个子进程。旧 baseline 刷新进程没有 CPU/RSS 字段，因此不伪造它的增量开销。工作台最大刷新批耗时 503.723 ms、无 HTTP 错误；全矩阵 loop lag P99 最大 8.2425 ms，最小平均在途为配置并发的 97.8427%。这些不代替仍未定的 TTFT 尾延迟结论。

矩阵中 Trace 默认关闭；不会把条件 guard 未触发称为全采样 Trace 验收。

首次错误基线是无 Git 的 archive 快照，harness source identity 失败，已停止该试跑并保留 setup-failure 报告。随后建立真实 Git clone 基线。所有失败试跑和浏览器失败原因保留，不混入有效配对，也不删除事实换取通过。

另执行 C32/64 chunks、Trace sample_rate=1 的实际发压功能探针。五次刷新、97 个查询无 HTTP 错误，Observation 未 degraded；以最终 `output_diagnostics` 为准，768 个 Span 导出、export failures=0、256 次输出诊断发送且 dropped=0，Observer complete=true。但 timeline outputs=0，原 guard 返回 `timeline_without_output_samples`，**此项未通过**。原因已核实：SQLite/Parquet 仅保存请求事实和 Trace 身份，逐输出诊断来自 `enrich_timeline` 的 Tempo `/api/v2/traces/{id}` 查询；本次 Go OTLP fixture 只接收并丢弃上传正文，没有 Trace 查询接口，results 默认指向未运行的 `127.0.0.1:3200`。没有删 guard、把 OTLP 接收当作查询证据或增加第二套输出事实。真实 Tempo 全采样时间线覆盖验收仍需对应后端前置条件；原始探针保留于 `workbench-trace-full-sampling-2026-10-12.jsonl.gz`。

## Standards review

使用 code-review 技能的独立只读 Standards 审查发现两项 P2：SQLite 身份异常使整个 jobs 列表失败、曲线分组二次方复制。均修复，并经该审查者复核；另加入目录符号链接拒绝。无未解决 Standards 发现。

## Spec review

独立只读 Spec 审查发现：比较返回导航错配、过期展开详情残留、终态手动刷新不完整、比较入口丢 Trial。均修复并有回归验证，审查者静态复核通过。长时观测另发现终态不能复用旧批次，已修复。无已知未解决 Spec 发现；最终性能结论独立于代码审查。

## 环境限制与证据边界

当前 M4/Colima VM 的标准 Docker 构建在原有 Paramiko import sanity guard 处 SIGILL；Python 与 Rust native 自检可运行，设置 `OPENSSL_armcap=0` 的独立测试镜像可通过依赖导入和真实只读容器验证。该设置仅用于本机隔离验证，未写入生产 Dockerfile，也未删改 sanity guard。**不能把该测试镜像称为标准生产镜像构建通过。** 以上是 2026-10-12 当轮记录。当前镜像在 aarch64 上仅当 `sve-probe` 的 `cntb` 失败时设置 `OPENSSL_armcap=0`，见[用户手册 7.1](user-guide.md#71-宿主机前置)。

Docker 测试容器及临时卷清理，Colima 停止并恢复原 Docker context。未验证真实 GPU/DCGM、服务端 SERVER span、真实模型生产容量；这些未提供前置条件。Grafana 导航、Go/client 执行链与正式结果准确性是已实际验证的不同范围。

交付前再次核对全部 72 个冻结文件 SHA、文件清单、原查询 Reader 和原验收函数；core/runtime/pipeline 相对 HEAD 无改动，Git index 为空，HEAD 仍为 `e54d5354`。证据为 `workbench-final-integrity-2026-10-12.json.gz`。实现、行为、冻结查询和分发验证已完成；性能仍有上述七个未定项，真实 Tempo 覆盖与标准 M4 Docker 构建未通过，均保留原门槛和证据。使用和启动方式见 [workbench.md](workbench.md)。
