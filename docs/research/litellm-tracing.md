# LiteLLM tracing 实现与本项目可借鉴部分

核查日期：2026-09-08。范围：LiteLLM 官方文档及 GitHub `main` 的 OTel v1/v2 关键源码。此次未取得可固定的 commit SHA：GitHub API 直连超时，网页读取存在不同缓存时间；因此下面是已读取实现的设计分析，不是某个 release 的完整审计，也未运行 LiteLLM 集成测试。

## 结论

可以借鉴其标准化语义、明确的上下文父子关系、单次导出和有界状态；不建议为 tracing 引入 LiteLLM 代理或改用它的请求执行路径。本项目已经具备独立 Observer 和 OTLP 导出，重点应是补齐跨服务验证、语义映射与故障验收。

## 两代实现需要区分

官方当前同时提供 v1 与 opt-in v2；v2 通过 `LITELLM_OTEL_V2=true` 启用，默认关闭。v1 从 1.81.0 起可将 LLM 属性合并到代理父 span，只有显式开启 `USE_OTEL_LITELLM_REQUEST_SPAN` 或缺少父 span 才生成独立 LLM span。纯 SDK 与 Proxy 的根节点不同，不能混为一谈。[v1 文档](https://docs.litellm.ai/docs/observability/opentelemetry_integration)

v1 `_handle_success` / `_handle_failure` 接收 start/end 时间、处理父上下文并构造或更新 span；同步及异步 callback 都可能调用它们，因此有 `_emit_once` 去重。失败路径设置 ERROR 并记录异常。[v1 源码](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/opentelemetry.py)

## v2 如何组织 trace

官方展示的结构如下，auth、guardrail、LLM 与数据库操作按实际工作归属组织。FastAPI instrumentation 创建 HTTP SERVER span，LiteLLM callback 创建业务 span。[v2 文档](https://docs.litellm.ai/docs/observability/opentelemetry_v2)

```text
调用方 trace
└─ POST /v1/chat/completions  SERVER
   ├─ auth ...              INTERNAL
   │  └─ postgres ...       CLIENT
   ├─ execute_guardrail ... INTERNAL
   ├─ chat <model>          CLIENT
   └─ batch_write_to_db ... CLIENT
```

包内 README 解释了重要的父节点选择：LLM 与 guardrail 使用请求入口捕获的稳定 request-root anchor；DB/service 使用当前活动 span，所以鉴权中的 DB 查询属于 auth。仅依赖 ambient context 会使请求 span 错挂到 auth 下，或使 detached callback 成为孤立根节点。README 同时说明不再为重复表达 LLM/router 工作的每个 service hook 都生成 span。[OTel 包 README](https://github.com/BerriAI/litellm/tree/litellm_internal_staging/litellm/integrations/otel)

入口提取 W3C `traceparent` 只能证明“客户端 → LiteLLM”上下文能够衔接。此次没有建立“所有 provider 出站请求统一注入、服务端都接受并导出”的源码证据；不能据此声称已经覆盖模型内部排队、prefill/decode 或 GPU 执行。完整链路仍取决于下游 instrumentation 与实际传播验证。[v2 文档](https://docs.litellm.ai/docs/observability/opentelemetry_v2)

## 调用生命周期、streaming 与 retry

`OpenTelemetryV2` 是 `CustomLogger` 适配器。`log_pre_api_call` 在上游调用边界记录开始时间，有可用父节点时立即打开 span；线程池中拿不到上下文时仅保存开始时间，异步结束 callback 再补建。synthetic 的鉴权/限流拒绝标记不会伪造上游调用 span。[logger.py](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/otel/logger.py)

同一个 `call_id` 再次进入 pre-call 时保留第一个 carrier；这不是“每一次物理 Attempt 均有独立 span”的证明。open-call map 上限为 10,000；被驱逐且始终没有结束 callback 的调用不会导出，晚到的真实结束则可经 deferred 路径导出。因此有界内存不等于 trace 无损，也不能据此认定所有取消/断流都有完整终态。[logger.py](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/otel/logger.py)

`SpanEmitter` 按 `(call_id, role)` 使用有界 LRU 去重，处理 streaming 同时触发 sync/async callback 的重复。它统一执行属性 mapper、异常状态及 end；失败记录异常并设置 ERROR，成功保持 UNSET。这里的去重服务于日志调用粒度，不能替代本项目 `(turn_id, attempt_no)` 的正式执行事实。[emitter.py](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/otel/emitter.py)

## 标准语义、隐私与导出

v2 把日志 payload 解析成类型化 span data，再经 mapper 转成 `gen_ai.*` 等属性。默认 `capture_content=False` 时 `messages_in` / `choices_out` 是空序列，输出 finish reasons 仍可保留。service metadata 还单独过滤 secret、authorization、header 等敏感键及原始内部对象。这种在映射前收窄数据的做法比在每个后端分别脱敏更容易控制。[payloads.py](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/otel/model/payloads.py)

配置默认 `no_content`；多个 exporter 共享 provider，按 exporter 安装 processor。当前还支持 legacy/vendor 属性词汇，本项目不需要照搬其兼容层。开关解析带启动缓存，代码注释明确说明反复解析环境曾造成吞吐回退。[config.py](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/otel/model/config.py)

导出复用官方 OTLP HTTP/gRPC exporter：生产网络 exporter 默认搭配 `BatchSpanProcessor`，console/in-memory 默认 `SimpleSpanProcessor`。因此不能笼统说其 tracing 全部移出请求线程：开始 span、映射属性仍有本地开销，console 默认同步。源码使用标准 OTel SDK 不等于经过本项目相同压测口径的非干扰验证。[providers.py](https://github.com/BerriAI/litellm/blob/main/litellm/integrations/otel/plumbing/providers.py)

## 与 perf-benchmark 的对照和建议

本项目已有 Turn trace、Attempt child、稳定 ID、HTTP `traceparent` 注入，以及从 SQLite 事实向独立 Observer 派生 OTLP spans 的路径。正文白名单、有界诊断队列及错误/慢请求摘要已有各自约束；正式统计保持 SQLite 权威。这些责任边界应保留。[observation.md](../observation.md)、[observation_export.py](../../perf_benchmark/integrations/observation_export.py)

建议按下面顺序借鉴，均是后续设计建议，本次未修改实现：

1. **先验证传播闭环**：用可控 OpenAI-compatible 服务接收请求并导出 SERVER child，断言 trace ID、parent span ID 与 Attempt 匹配，再验证真实 vLLM/SGLang。接上 LiteLLM 只能扩展观测的一段，不能替代模型服务验证。
2. **统一导出语义**：在 Observer 侧把已冻结事实映射到适用的 `gen_ai.*`，保留 `benchmark.*` 的 Run/Trial/Session/Turn/Attempt 身份，不改变测量公式、单位和 unavailable 语义。
3. **借鉴生命周期验收**：覆盖成功、失败、取消、重复通知、重试、流式结束和晚到回调；每个 Attempt 独立导出，不套用 LiteLLM 相同 call ID 的合并策略。
4. **维持有界诊断成本**：属性白名单、大小限制和丢弃计数应可验证；OTLP 失败不影响正式事实，错误/慢请求补摘要也不冒称恢复了全部下游 spans。
5. **保留隔离结构**：不把活跃 OTel SDK span 或 callback mapper 放进收流计时热路径；若需要阶段诊断，以冻结时间事实导出，并通过相同负载 A/B 证明开销可接受。

本次仅做源码与文档分析，未测 LiteLLM 的性能，也未验证真实模型服务端完整 trace。
