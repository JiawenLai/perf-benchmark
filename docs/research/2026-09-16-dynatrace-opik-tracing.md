# Dynatrace、Opik 对 benchmark tracing 的价值

核查日期：2026-09-16。范围：官方公开文档；未部署产品、未验证租户许可与真实模型端，也未测量接入开销。本文区分官方能力、项目已有路径与设计建议。

## 结论

Dynatrace 更适合已有企业可观测平台的服务链路、基础设施与 AI 调用关联；Opik 更适合 LLM 应用的质量评估、prompt 实验及调用调试。两者可以作为 OTLP 下游，但更换展示后端不会产生当前服务端没有采集的 queue、prefill、decode 或 GPU 执行事实。对本项目，优先补齐跨服务传播验证和标准语义映射，比新增专用 SDK 更直接。这里是适配性判断，不是产品性能实测。

Dynatrace 的 AI Observability 接收 OpenTelemetry 数据，使用 GenAI 语义表达模型、token 与调用信息；Opik 官方核心能力还包括 LLM-as-judge、实验及 prompt 优化。[Dynatrace AI/OTel](https://docs.dynatrace.com/docs/observe/dynatrace-for-ai-observability/get-started/opentelemetry)、[Opik 概览](https://www.comet.com/docs/opik/)

## 接入与边界

| 项目 | Dynatrace | Opik |
| --- | --- | --- |
| OTLP | SaaS/ActiveGate 提供 traces、metrics、logs 接口；要求 HTTP 和二进制 protobuf，不直接支持 gRPC/JSON | 官方 OTel 集成当前支持 HTTP；本次建立的是 trace 接入证据，不把它视为通用 metrics/logs 后端 |
| Trace URL | `https://{environment}.live.dynatrace.com/api/v2/otlp/v1/traces` | `https://www.comet.com/opik/api/v1/private/otel/v1/traces` |
| 身份/鉴权 | `Authorization: Api-Token …`，trace token 需 `openTelemetryTrace.ingest` | 文档示例使用 `Authorization`、`projectName`、`Comet-Workspace`；按托管模式核验 |
| 部署 | 本次核验 SaaS/ActiveGate；不能把本地 Collector/ActiveGate 等同于免费自托管完整平台 | 可自托管；本地安装用于起步、非生产；Kubernetes 为生产路径，自托管概览明确用户管理功能例外 |

来源：[Dynatrace OTLP API](https://docs.dynatrace.com/docs/ingest-from/opentelemetry/otlp-api)、[Opik OTel](https://www.comet.com/docs/opik/integrations/opentelemetry)、[Opik self-host](https://www.comet.com/docs/opik/self-host/overview)。Dynatrace 文档还要求普通 ActiveGate OTLP 数据补齐 host resource attributes 才能正确关联拓扑。

Dynatrace ingest 文档限制 span 结束时间最多早于接收时间 60 分钟、最多晚于接收时间 10 分钟；这意味着从旧 SQLite 重放原始时间 spans 需要先验证可接收性，不能靠修改历史时间伪造当前执行。文档中的 128 attributes/events/links 带脚注，指 **OTel SDK 常见限制，而非 Dynatrace 限制**。ActiveGate trace 请求大小上限列为 8 MB。[trace ingest 限制](https://docs.dynatrace.com/docs/ingest-from/opentelemetry/otlp-api/ingest-traces)

## Propagation、采样与正文

Dynatrace 支持 W3C trace context 和 OneAgent/OTel 混合传播；传播仍要求参与服务提取父上下文并产生 spans。Opik SDK 文档采用 `opik_trace_id`、`opik_parent_span_id`，其远端 OTel 桥将这两个值转成 `opik.trace_id`、`opik.parent_span_id` 属性。不能据此认定它与本项目 W3C IDs 原样等价；标准 OTLP 路径应先做身份及父子关系验收，避免在 Executor 引入另一套 ID/headers。[Dynatrace propagation](https://docs.dynatrace.com/docs/observe/application-observability/distributed-tracing/tracking-transactions)、[Opik distributed traces](https://www.comet.com/docs/opik/latest/tracing/advanced/log_distributed_traces)

Dynatrace Adaptive Traffic Management 主要针对 Full-Stack/OneAgent，文档明确普通 OTLP 流量并不自动受同一控制覆盖。不能默认平台会替 benchmark 解决采样成本。Opik online evaluation 的 sampling rate 控制“哪些生产 traces 被评分”，不是 trace 采集抽样。本次没有建立 Opik 原生通用 trace tail-sampling 能力证据。[Dynatrace ATM](https://docs.dynatrace.com/docs/ingest-from/dynatrace-oneagent/adaptive-traffic-management/adaptive-traffic-management-saas-dps)、[Opik evaluation rules](https://www.comet.com/docs/opik/production/online-evaluation/rules)

Opik 有 SDK anonymizers，可在发送前处理 input/output/metadata；这不是外部直接 OTLP 导入自动套用同一 SDK hook 的证明。Dynatrace 可通过 Collector 转换、遮蔽敏感数据。本项目已有正文不入诊断存储的约束，应继续使用事实白名单；不得为填满产品界面而导出 prompt、response、鉴权 header。[Opik anonymizers](https://www.comet.com/docs/opik/production/gateway-guardrails/anonymizers)、[Dynatrace OTLP API](https://docs.dynatrace.com/docs/ingest-from/opentelemetry/otlp-api)

## 能否解释 vLLM 与 GPU 性能

vLLM 官方指标设计列出 queue/prefill/decode 等服务端性能证据；具体可用项依赖 engine 和版本。详细 trace 开关需要显式配置，官方警告可能使用昂贵或阻塞操作、影响性能。因此无论接 Dynatrace、Opik 或 Tempo，都要先确认部署版本实际导出什么，不能用客户端 E2E 减 TTFT 冒充 GPU decode 时间，也不能把详细 tracing 下测得性能当成无 tracing 基线。[vLLM 指标设计，版本 0.15.0](https://docs.vllm.ai/en/v0.15.0/design/metrics/)、[vLLM trace 配置与开销说明](https://docs.vllm.ai/en/stable/cli/bench/latency/)

推论：queue/prefill/decode 归因需要模型服务 instrumentation；GPU 资源与 kernel 诊断仍需要相应 metrics/profiling 数据源。OTLP 后端只能关联已上报证据，无法从现有客户端 spans 补出缺失观测。

## 对本项目的最小建议

现有路线是 SQLite 冻结事实经独立 Observation 导出，Alloy 发往 Tempo；当前导出使用 `benchmark.*`，缺少 `gen_ai.*` 适配。该事实由本次主任务检查 `integrations/observation_export.py`、`app/observe.py` 和 Alloy 配置确认；本文没有调整实现。正式事实仍以 SQLite 为准。[Observation 契约](../observation.md)、[已有 LiteLLM 对照](litellm-tracing.md)

1. 先保留当前后端，验证同一 Attempt 的 `traceparent` 能贯通网关和实际模型端，并验证错误、重试、取消时身份和父子关系。
2. 在 Observer/导出边界从现有事实增加适用的标准 GenAI/resource 字段；保留 benchmark 身份、计量单位与 unavailable 原因。属性预算验证整个 exporter/provider，不把 240 项软预算误认为 SDK 一定允许。
3. 若已有 Dynatrace，先由 Alloy/Collector 增加隔离的试验出口，核对时间窗口、属性、模型识别、父子关系、drop/retry 和背压；本项目不必新增 Dynatrace 专用执行插件。
4. 若有质量评估/prompt 实验需求，再独立评估 Opik。仅为推理吞吐与尾延迟诊断，其引入价值较低；正文和 judge 工作不能进入压测热路径。
5. 后续接入必须相同负载对照测量客户端 CPU、内存、loop lag、吞吐与尾延迟，验证诊断失败不破坏正式结果。低比例抽样不能宣称保证保留所有后见的慢请求/错误。

以上为调研与建议；未修改代码、部署配置，也未完成任一产品的集成验收。

## 补充：不引入平台，借鉴 Opik 源码

按后续讨论，本节关注现有工具自身优化，不建议安装平台。本次直接读取 GitHub `main` 源码；没有固定 commit，因此链接代表核查时分支内容，不是某一 release 的完整审计。仓库根 LICENSE 为 Apache License 2.0。[LICENSE](https://github.com/comet-ml/opik/blob/main/LICENSE)

**筛选异常时保留祖先路径。** `constructDataMapAndSearchIds` 建立 ID 索引与直接匹配集合；`addAllParentIds` 递归收集祖先，Set 避免重复访问。`TraceTreeViewer` 随后保留“匹配节点或祖先”，并用 `isInSearch` 区分直接命中和上下文。这比把错误/慢节点孤立列出更利于定位。值得在现有 request timeline 加上同类筛选，但仅搜索已经允许的事实，不照搬其 input/output 正文搜索。[helpers.ts](https://github.com/comet-ml/opik/blob/main/apps/opik-frontend/src/v2/pages-shared/traces/TraceDetailsPanel/TraceTreeViewer/helpers.ts)、[TraceTreeViewer.tsx](https://github.com/comet-ml/opik/blob/main/apps/opik-frontend/src/v2/pages-shared/traces/TraceDetailsPanel/TraceTreeViewer/TraceTreeViewer.tsx)

**大 trace 只渲染可视节点。** `VirtualizedTreeViewer` 复用 `@tanstack/react-virtual`，处理展开后的 flattened tree，以节点 ID 作 key；源码配置估计行高 38、overscan 5，并在选中节点变化时定位滚动行。可以借鉴“派生树与可视渲染分离”，避免请求数增大后一次创建全部 DOM；具体实现复用本项目已有前端栈，不为照搬参数引入 React。[VirtualizedTreeViewer.tsx](https://github.com/comet-ml/opik/blob/main/apps/opik-frontend/src/v2/pages-shared/traces/TraceDetailsPanel/TraceTreeViewer/VirtualizedTreeViewer.tsx)

本项目已经有 request timeline、coverage 与 `/api/compare`，以上建议是在既有视图增强异常定位，不重新建设三套能力。主任务还核验客户端 `started -> first_output` 被显示为 Prefill：应优先使用“客户端首输出等待”等准确名称，并将服务端真实 prefill/decode 单独注明来源。缺失节点与抽样空洞也应使用现有 coverage 表达，不能以 UI 补树伪造服务端事实。相同样本的前后并排 timeline 是后续候选增强，本次没有取得 Opik 对应 comparison 实现证据，故不把该建议冒称为已核验的 Opik 算法。

需要反向注意其缺失父节点处理：上述 `TraceTreeViewer` 组树只把无 parent 的 span 挂到 trace root，或在 parent 已存在时挂到 parent；其余 span 没有在该段代码中挂接。因此不能照搬为“完整的 partial tree 方案”。本项目若补充树形视图，应把 orphan 明确标为父节点缺失并保持可见，不能默认过滤掉它；这是依据源码提出的改进建议。[组树实现](https://github.com/comet-ml/opik/blob/main/apps/opik-frontend/src/v2/pages-shared/traces/TraceDetailsPanel/TraceTreeViewer/TraceTreeViewer.tsx)
