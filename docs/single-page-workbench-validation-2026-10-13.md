# 工作台与 Grafana 同页验收记录

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

2026-10-13。用户选择工作台内嵌 Grafana，在同一个页面切换正式结果与诊断。实现、部署配置和文档已同步，未 commit/push。

本文保留静态 fixture 验收的范围与原始结果。随后用户授权 Mock OpenAI 的[动态端到端验证](single-page-workbench-e2e-2026-10-13.md)已补充实际页面启动、运行中刷新、比较、取消和真实客户端 Span，并修复旧 Explore URL 与空图默认坐标问题。

## 实现

- Run 页面提供「正式结果 / Grafana 诊断」切换；Turn 和各 Attempt 的 Trace 在页内打开、返回。保留 Run、Trial、时间范围、时区与 Trace 身份，以及未采样、缺失和过期状态。
- 默认只加载正式结果。进入诊断时暂停结果图表、明细和重查询；返回结果、隐藏浏览器页面、详情过期或所选请求身份改变时卸载诊断 iframe。iframe 的 load 只表示文档加载完成，登录、HTTP 和查询错误由 Grafana 显示。
- 标准部署由固定版本 Nginx 统一发布 `127.0.0.1:8088`：`/` 转交 results，`/grafana/` 转交 Grafana。results 与 Grafana 不直接发布宿主机端口；管理员也从统一入口登录。
- 唯一公开基址为 `WORKBENCH_PUBLIC_URL`，标准部署支持 HTTP(S) origin 和根路径。Grafana 开启内嵌与子路径服务，保留登录和默认 SameSite=Lax Cookie；代理保留 Host/Origin、WebSocket，并限制同源嵌入。
- 固定看板的顶层静态导航加 `/grafana`；字段/dataLink 保留原表达式，由 Grafana 原生补子路径。导航在 iframe 内进行，删除工作台回链。实际点击验证发现并修复了重复前缀和重定向丢失公开端口的问题。
- 根 README、deploy 两份 README、环境变量示例、user-guide、workbench 与 run-observation 文档均已同步。正式指标继续从 ResultReader 派生。

## 验证

| 检查 | 结果 |
| --- | --- |
| `uv lock --check`、相关 Ruff、diff whitespace | 通过 |
| 部署 / 工作台 / 实际 CLI 控制的相关 pytest | 32 passed |
| 完整 pytest | 1350 passed、47 skipped，289.50 s，无 warning |
| 前端单元测试 | 16 passed |
| TypeScript、Prettier、production build | 通过 |
| 无外部诊断后端的浏览器测试 | 7 passed，覆盖冻结结果分页、过期明细、比较与实际 CLI 取消 |
| 真实同源 Grafana 浏览器测试 | 1 passed：页内登录、Run 面板、无新标签、返回结果卸载 iframe |
| Compose 配置、shell / Python 语法 | 通过 |

真实运行使用生产 Nginx 配置、Grafana 11.6.11、Infinity 4.0.0、Business Table 3.6.1、Business Variable 4.1.0，以及生产 `create_app` / ResultReader 与既有冻结 fixture。当前生产导航 helper 在隔离看板副本上实际执行后，Run 列表、动态 Run 链接和 Explore 均在原 iframe 内加载，浏览器始终只有一个标签；Run、Trial、时间、时区得到保留。返回正式结果后 iframe 数为零。

真实 HTTP 验证覆盖 health/login、Cookie Path=/grafana、SAMEORIGIN/CSP、相对重定向和 Grafana Live WebSocket 101。Infinity 后端实际调用生产结果 API：Run 面板返回 `edges-64` 的真实记录，统计面板返回 17 行；TTFT 的 n=32、eligible_n=48、mean=0.0475 s、P90/P99=0.05 s，与直接 ResultReader HTTP 结果一致。按照 fixture 的实际测量桶区间查询，TTFT 趋势也返回 mean=0.0475、P90=0.05。

所有隔离容器、网络、volume、验证浏览器与 host fixture 已清理；临时凭据已删除，Colima 恢复 stopped，Docker context 恢复 default。

## 验证边界

- 这是页面、代理、登录、导航及正式结果数据链验证。模型输入仍为 fixture，未验证真实 vLLM/SGLang、GPU、服务端 SERVER span 或生产容量。
- 本轮没有启动服务/GPU/Trace/日志/profiling 后端，其面板可以显示不可用或查询错误。fixture 的 Trace ID 为空；Explore 用明确的 synthetic ID 验证路由，没有声称取得真实 Span。
- fixture 的 Run 创建时间与测量时间刻意不同，默认 Run 时段趋势为空；按实际测量桶时段得到上述数据，不将这项合成 fixture 行为称为生产时钟问题。
- 本轮没有重跑五分钟轮询或原 180 次性能矩阵。此前 29 passed / 7 inconclusive、工作台比较 14 passed / 4 inconclusive 仍保留；新增内嵌查询负载不能继承此前的性能资格结论。
- 本轮验证了实际 Nginx/Grafana 运行，未重建完整标准生产工具镜像。此前 M4/VZ VM 的 cryptography/OpenSSL SIGILL 构建阻塞仍未关闭，未加入 CPU mask 或降级依赖。该句是 2026-10-13 当轮记录。当前镜像在 aarch64 上仅当 `sve-probe` 的 `cntb` 失败时设置 `OPENSSL_armcap=0`，见[用户手册 7.1](user-guide.md#71-宿主机前置)。

## 原始证据与使用

- [完整 pytest 日志](../benchmarks/reports/workbench-single-page-pytest-2026-10-13.log.gz)
- [真实 Grafana JSON 证据](../benchmarks/reports/workbench-single-page-grafana-2026-10-13.json.gz)
- [真实运行详细记录](../benchmarks/reports/workbench-single-page-grafana-2026-10-13.md.gz)
- [HTTP / WebSocket 复验脚本](../benchmarks/reports/workbench-single-page-grafana-check-2026-10-13.mjs.gz)：需要新建一次性凭据并启动隔离服务；文件不含密码或会话 token。
- [工作台使用说明](workbench.md)、[部署说明](../deploy/README.md)。

Grafana 官方说明：[内嵌配置](https://grafana.com/docs/grafana/latest/administration/configuration/#allow_embedding)、[嵌入与登录要求](https://grafana.com/docs/grafana/latest/dashboards/share-dashboards-panels/#share-an-embed)。
