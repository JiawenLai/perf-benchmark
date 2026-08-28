# 性能统计网关与无损外挂代理调研（官方一手资料）

> Agent 内部调研快照，不是当前产品功能承诺。

## 结论先行

用户要做的产品更准确地叫 **performance observability gateway**：请求仍由网关转发，统计链路异步旁路；它不是传统压测器，也不应把完整请求体默认落盘。没有一个项目同时在“协议透明、LLM 流式细粒度指标、低开销、脱敏和故障隔离”上都最优，建议采用成熟代理的转发内核，加一个受限的遥测采集层。

优先级建议：

1. **首选 Envoy 作为透明转发内核**，用原生 HTTP 统计和 access log，只有需要请求/响应内容或 chunk 级事件时才启用 ext_proc/自定义 filter。
2. **OpenTelemetry Collector 作为网关外的异步汇聚层**，不要把 Collector 当反向代理。
3. 若团队更熟悉 Nginx/Lua，**APISIX** 是插件化实现的现实选择；纯 Nginx/OpenResty 可做轻量外挂，但需要自行维护指标、脱敏和队列。
4. **LiteLLM Proxy、Helicone** 适合借鉴 LLM 字段和成本统计，不适合作为“绝对无损”的通用代理基座。

## 项目对比

| 项目 | 透明转发与流式 | 性能统计能力 | 脱敏/故障隔离 | 适合作为本项目基座 |
|---|---|---|---|---|
| Envoy | HTTP filter 链和 router filter 原生转发；ext_proc 支持 request/response headers、body 及 streaming body，但外部处理会进入请求路径 | 原生 counters、gauges、histograms、访问日志；可按 upstream/downstream 维度统计 | filter 可限制处理模式；外部处理服务故障策略可配置为 fail-open/close，统计服务应只读异步 | **最适合**，但要避免在每个 chunk 同步调用 ext_proc |
| OpenTelemetry Collector | 不是代理；receiver/processor/exporter 管数据，需由网关产生 telemetry | batch、memory_limiter、队列/重试和 OTLP exporter，适合异步汇聚 | Collector 进程与网关隔离；应配置 bounded queue，满载时丢 telemetry 而不是阻塞请求 | **配套组件** |
| Kong Gateway | Nginx/OpenResty 代理，插件在请求/响应生命周期运行；可代理 SSE，但插件可能改变或缓冲响应 | Prometheus 插件和日志/追踪插件成熟 | 插件链可做脱敏；插件执行在数据面，异常与 CPU 开销需单独压测 | 可借鉴产品形态，不建议为本项目引入完整控制面 |
| NGINX/OpenResty | `proxy_pass` 转发成熟；`proxy_buffering off` 可关闭响应缓冲，适合 SSE；mirror 是旁路子请求但不是完整 telemetry 队列 | 原生变量、日志；OpenResty Lua 可自行计时和采样 | 需自行实现 body 读取、脱敏、限长和异步队列；Lua 逻辑错误可能影响 worker | 适合极简 sidecar，需大量自研 |
| Apache APISIX | 基于 Nginx/OpenResty；有 proxy-buffering、Prometheus、OpenTelemetry、HTTP logger 等插件 | 插件直接暴露路由/状态码/延迟等 Prometheus 指标，并可导出 trace/log | 插件可配置采样和字段；插件执行仍在数据面，配置/etcd/control-plane 复杂度较高 | **Nginx 路线首选** |
| Higress | 基于 Istio/Envoy 的云原生网关，支持 HTTP/LLM 场景和可观测性扩展 | 继承 Envoy 指标并提供网关观测能力 | 需按其部署模型接入，独立外挂的最小安装成本高 | 借鉴 Envoy 架构，不直接嵌入 |
| LiteLLM Proxy | 面向 OpenAI/多供应商 API 的 Python 网关；支持 streaming 和 Prometheus endpoint | LLM 请求、token、成本、模型/供应商维度统计丰富 | callbacks/logging 可能读取内容并位于请求路径；协议转换和重试意味着不保证原样转发 | 借鉴 LLM 指标 schema，不作为无损内核 |
| Helicone | OpenAI-compatible observability gateway，改 base URL 即可接入，记录请求/响应和成本等字段 | LLM 维度日志、成本和性能分析完整 | 核心价值是记录/分析，必须核对数据保留、脱敏和供应商依赖；不应默认保存 prompt/response | 借鉴产品交互和字段，不作为通用透明代理 |

## 一手资料核对

### Envoy

- Envoy 统计系统原生支持 counters、gauges、histograms，并把 HTTP upstream/downstream 统计作为标准可观测性能力：[Statistics](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/observability/statistics)。
- HTTP filter 在消息层处理 headers/body/trailers，decoder/encoder 都可以停止或继续迭代，因此可以在响应 encoder 的流式 body 事件上计算 TTFT，而不必解析底层 HTTP/1.1 或 HTTP/2：[HTTP filters architecture](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/http/http_filters)。
- `ext_proc` 是外部处理 HTTP filter，可对 request/response headers、body 以及 body streaming 发送处理事件；处理服务处于过滤器数据路径，因此应把它用于有限事件或采样，而不是每个 token 都同步 RPC：[External Processing Filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/ext_proc_filter)。
- router filter 负责把请求路由到 upstream，并在响应路径回传数据：[Router filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)。这使 Envoy 很适合把“转发”和“统计 filter”分层。
- Envoy 的 tap 是诊断/抓包能力，不应直接当作生产遥测管线：[Tap filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/tap_filter)。

**借鉴边界**：使用原生 request duration、upstream duration、status、bytes 和连接指标；TTFT、流式 chunk 数等 LLM 指标用一个本地 filter/adapter 计算后投递有界队列。不要把完整 body 发给 ext_proc，除非用户显式开启并设置大小上限。

### OpenTelemetry Collector

- Collector 的官方定位是 vendor-agnostic telemetry pipeline，由 receiver、processor、exporter 和 service pipeline 组成：[Collector overview](https://opentelemetry.io/docs/collector/)。
- 配置模型明确把 receiver/processor/exporter 串成 pipeline，并允许独立配置多个 pipeline：[Configuration](https://opentelemetry.io/docs/collector/configuration/)。
- Collector 适合承接网关的异步事件、批处理和导出；它本身没有 reverse-proxy 的协议透明性，因此不能替代网关。
- Collector 文档提醒：同一 receiver fan-out 到多个 pipeline 时可能同步调用，阻塞的 processor 会反过来阻塞 receiver；因此网关前面仍应有本地有界队列，Collector 也应配置 `sending_queue`/batch，队列满时丢 telemetry：[Collector architecture](https://opentelemetry.io/docs/collector/architecture/)、[configuration](https://opentelemetry.io/docs/collector/configuration/)。
- Collector 安全建议要求 receiver/exporter 默认加密、最小权限和敏感配置脱敏；这适合客户侧部署时作为独立进程，而不是把凭据塞进转发代码：[Security best practices](https://github.com/open-telemetry/opentelemetry-collector/blob/main/docs/security-best-practices.md)。

### NGINX/OpenResty

- Nginx `proxy_pass` 提供成熟的 HTTP 反向代理：[ngx_http_proxy_module](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)。
- `proxy_buffering` 可关闭；关闭后响应会在收到时立即同步转发给客户端，适合 SSE/分块响应，但会把慢客户端的背压直接带入连接：[proxy_buffering](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_buffering)。
- `proxy_request_buffering off` 可让请求体边接收边发往 upstream；这对大请求/上传和流式输入有帮助，但 HTTP/1.1 chunked 请求仍受版本和 buffering 条件约束：[proxy_request_buffering](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_request_buffering)。
- `mirror` 模块会创建后台 mirror 子请求，但 mirror 响应被忽略；它适合复制有限请求元数据，不等同于可靠的结果统计队列：[ngx_http_mirror_module](https://nginx.org/en/docs/http/ngx_http_mirror_module.html)。

### Apache APISIX

- APISIX 的 Prometheus 插件提供 Prometheus 指标采集与持续监控，并覆盖路由/服务等网关维度：[Prometheus plugin](https://apisix.apache.org/docs/apisix/plugins/prometheus/)。
- 官方示例暴露 `apisix_http_status`、`apisix_http_latency`、`apisix_bandwidth` 等指标，并支持 `extra_labels`；upstream 地址、route 名等标签必须限制基数，否则会把性能统计本身变成 Prometheus 内存风险：[Prometheus plugin](https://apisix.apache.org/docs/apisix/plugins/prometheus/)。
- 官方插件目录同时提供 `proxy-buffering`、`opentelemetry`、`http-logger` 等扩展，说明“转发控制、指标、trace、异步日志”可以组合，但每个插件仍属于数据面路径：[Plugin index](https://apisix.apache.org/docs/apisix/plugins/)。
- APISIX 的架构和插件实现位于官方仓库，可检查 Lua worker 生命周期和 batch processor 的有界行为：[apache/apisix](https://github.com/apache/apisix)。

### Kong Gateway

- Kong 官方把 Gateway monitoring 定位为 Prometheus、日志和 tracing 等运行时观测能力：[Monitoring](https://developer.konghq.com/gateway/monitoring/)。
- Kong 插件在代理生命周期内执行，所以内容脱敏、body 解析和自定义指标会增加数据面开销；这正是需要对本项目“统计失败不影响转发”做额外隔离的地方。

### LLM 专用项目

- LiteLLM Proxy 官方文档提供 Prometheus metrics endpoint，并按 LLM 请求暴露 token、延迟等指标：[Prometheus metrics](https://docs.litellm.ai/docs/proxy/prometheus)。其定位是统一供应商 API 与路由，不是字节级透明转发器；重试、fallback、请求转换都应在本项目中关闭或明确记录。
- Helicone 官方仓库把自己定位为 LLM observability platform，并支持把 OpenAI `base_url` 指向其 gateway：[Helicone README](https://github.com/Helicone/helicone/blob/main/README.md)。可借鉴其 request/response、成本和模型标签，但生产部署前必须单独审计原文保存和脱敏策略。
- OpenTelemetry GenAI semantic conventions 已迁移到官方 `semantic-conventions` 仓库，字段可对齐 provider/model、server latency、input/output token 等语义，避免自定义指标孤岛：[GenAI semantic conventions](https://github.com/open-telemetry/semantic-conventions/tree/main/docs/gen-ai)。
- `llm-d`、SGLang 等项目主要解决推理服务、调度或模型运行时，不是通用的前置观测网关；本调研不把它们作为代理基座。

## 对本项目的推荐架构

```text
client -> transparent proxy -> customer service
             |                 |
             +-- local metrics +-- response stream observer
                    |
              bounded async queue (drop telemetry on overload)
                    |
              OTel Collector / Prometheus / SQLite exporter
```

最小事件模型只记录：request id、route/model、status、error class、request/response bytes、TTFT、total latency、output token count（无法可靠解析时为空）、sampled trace id。默认不保存 prompt/response 原文；如需调试，使用显式采样、字段 allowlist、最大字节数和哈希。

“无损”应定义为 **协议语义透明、流式及时转发、统计链路故障不阻塞请求**，而不是保证代理零 CPU/零延迟。验收至少覆盖 SSE、chunked response、压缩、取消、超时、上游 5xx、慢客户端、队列满和 telemetry exporter 故障。

## 参考链接总表

- [Envoy statistics](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/observability/statistics)
- [Envoy ext_proc](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/ext_proc_filter)
- [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/)
- [Nginx proxy module](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)
- [Nginx mirror module](https://nginx.org/en/docs/http/ngx_http_mirror_module.html)
- [Apache APISIX Prometheus](https://apisix.apache.org/docs/apisix/plugins/prometheus/)
- [Kong monitoring](https://developer.konghq.com/gateway/monitoring/)
- [LiteLLM Prometheus](https://docs.litellm.ai/docs/proxy/prometheus)
- [Helicone repository](https://github.com/Helicone/helicone)
