# 请求诊断时间线实施计划

2026-11-05 范围更新。本文中的平台 Nsight 报告入口已移除，CUDA 诊断使用独立 `nsys` 和 Nsight Systems。当前操作见 [Observation 说明](observation.md#推理引擎接入与验证界限)。

## 已确认范围

在 Grafana 的 Run 页面增加多请求共用时间轴的诊断展示，支持共享时间框选、请求重叠、
输出时间点与相邻输出间隔。用户最终明确不接服务端埋点，Prefill/Decode 根据
perf-benchmark 的客户端统计展示：Prefill 标注为客户端 TTFT，Decode 为首次至末次
有效输出区间；均不声称是服务端或 GPU 的纯计算耗时。

## 数据责任与性能边界

- 只有 `observation.trace_mode: debug` 保存有界逐次输出诊断事件；benchmark/observe 不采集该序列。
- 复用既有 Trace head sampling；只对采样 Attempt 保留前 512 个输出时间戳，重试分别保存。
- 在公共 Metrics 后台批处理组装结果时，从既有完整样本提取时间戳。正式 ITL 计算仍使用
  原始完整样本，不改变公式、窗口、分母或测量点；不新增逐 chunk IPC、Hook 或响应正文。
- 保存到同一 Run SQLite，由 Saver 可靠交接。截断的诊断数据必须明确标注，不对尾部补点。
- Grafana 查询通过 ResultReader，限制所选时间窗及每页请求数量，不扫描并返回全 Run 事件。
- Trace 采样之外的错误/慢请求概要不能补造未保存的逐次输出序列。
- Nsight 不随 Trace 自动启动。平台内的原始报告入口已按文首范围更新移除；CUDA 诊断使用独立 `nsys` 与 Nsight Systems，不在本计划里恢复导入或面板。

## 实施顺序

1. 增加 Attempt 输出时间戳持久化契约，验证 Trace 开关、采样、截断、重试和取消。
2. 增加有界只读时间线查询，用客户端实际时间点生成明确命名的阶段。
3. 验证 Grafana 内置 State timeline 的区间与框选能力，复用现有 Infinity 数据源。
4. 一个 request 一条泳道，Prefill 后紧接逐段 ITL；重试共用泳道并由悬浮区分 Attempt。
   TPOT 仅悬浮显示，直接读取 Metrics；不当作时间段、不用 mean(chunk ITL) 替换。
5. 增加端到端与浏览器验证，执行 lock、pytest、核心行数检查以及 Trace on/off 对照。

## 验收边界

只使用 Run 时钟锚点换算同一客户端的时间；客户端输出间隔不是 GPU decode 执行耗时。
非流式或非文本响应不伪造 Prefill/Decode；数据缺失、采样、诊断截断以及未完成请求
均须在 UI 中说明。
已有结果不能补造输出序列。SQLite schema 11 拒绝旧版本，不增加 migration 或 fallback。
本计划不构成真实服务端或性能验证已完成的声明。
