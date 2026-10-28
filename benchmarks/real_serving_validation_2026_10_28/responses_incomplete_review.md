# Responses incomplete：语义复核与已实施修复

## 当前状态：已实施v13并完成验证

下文保留修复前的只读分析和当时的证据限制；其中“未执行诊断”“未修改生产代码”“hypothesis”均指相应历史阶段，不是当前状态。两条原始v12正式请求未保存reason，仍不能用后来的请求替它们回填原因；原SQLite/Parquet和导出事实没有改写。

后来唯一外部terminal诊断明确观察到max_output_tokens/error:null，支持复现与最小修复。现已实施：finish_reason保留原生status；incomplete_reason、response_error、response_error_code三个标量经NativeResult、冻结Attempt/Turn和既有extension_json保存。仅incomplete/max_output_tokens且error明确null作为成功；其他incomplete为ResponseIncomplete/service，failed或非null error为ResponseFailed/service，均不可重试。缺terminal EOF仍为IncompleteResponse/protocol，事件/status矛盾仍严格；不保存error message。物理artifact schema保持22，measurement contract为standard-window-v13，旧v12立即拒绝，无兼容或migration。

修复后的唯一正式同输入补验run-ad11394042b4成功，HTTP200，finish=incomplete、reason=max_output_tokens、response_error=False、code=None；usage75/30/105及cached0保留，原thinking设置未改。Attempt与Turn均succeeded，non_text的TPOT仍unavailable/non_text_output，raw clocks未改。证据为`.scratch/real-serving-2026-10-28/responses-budget-v13/real-inference-results.json`及`budget-semantic-evidence.json`。另一次独立Responses缓存矩阵沿用thinking=false、预算16，实际text输出14；不要与该non_text原输入补验混同。

已完成目标红→绿：Responses旧行为13失败→owning smoke16通过；4个MetricsRuntime→SQLite→Parquet往返场景通过。冻结源码的最终全量2954通过、50跳过、2取消选择，无warning，执行链语句/分支综合95.42%；Cargo debug/release各70测试、fmt、clippy及uvlock通过。完整汇总见`.scratch/real-serving-2026-10-28/product-fix-validation.json`；SGLang后续既有真实E2E gate另行唯一一次通过。成功人口定义变化已明确记入v13，没有以新合同重算原v12矩阵。

## 修复前只读分析（历史快照）

结论分两层：**已确认本工具丢失语义终态的原因，并把所有非 completed 状态和缺少协议终止事件混在 `IncompleteResponse` 中；尚不能确认本次两条真实请求一定因输出预算耗尽。** 现有测试固化了实现行为，但项目文档没有规定“合法预算终态必须作为压测请求失败”。修复前不能把两条既有正式失败结果改写为成功。

## 本次真实证据的边界

`normalization-sglang-ready/formal-evidence.json` 的 Run `run-71d3b99f7630`：HTTP 200，finish_reason `incomplete`，usage prompt/output 为 75/30，请求 cap32。`normalization-sglang-responses-cap256/formal-evidence.json` 的 Run `run-9c46e6cf8774`：相同终态与 HTTP 状态，usage 75/254，cap256。两者 `output_kind=non_text`，保留了实际 reasoning 输出事件时间和 usage。TPOT unavailable 原因是 `non_text_output`。

两个目录位于 `.scratch/real-serving-2026-10-28/`。未保存原始 terminal payload，因此目前没有观测到 `incomplete_details.reason` 或其 `error` 字段。输出 token 比 cap 少 2 不能证明原因；预算解释仍是 hypothesis。已获授权但尚未执行的一次定向诊断会捕获这些字段，保持原输入、cap32 和 thinking 设置，不保存完整生成正文，不重跑到通过。

## 官方定义与项目代码

OpenAI 把 `response.incomplete` 定义为响应以 incomplete 结束的事件；官方例子中的 `error` 可以为 null，原因单独放在 `incomplete_details.reason`。它与 `response.failed` 是不同事件。[Responses streaming events](https://developers.openai.com/api/reference/resources/responses/streaming-events)

输出预算覆盖 reasoning 和可见输出；预算或上下文空间耗尽可能在可见文本产生前就返回 incomplete/max_output_tokens。因此 reasoning-only 与 output usage 非零本身不表示协议损坏，也不能把这些 token 叫作可见文本 token。[Reasoning models](https://developers.openai.com/api/docs/guides/reasoning)

本工具代码：

- `perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs:61-68` 的 `Response` 只解析 status/output/usage，没有 incomplete_details 或 error。
- `decoder.rs:80-119` 先保存 usage、设置 done，随后只要 status 不等于 completed 就返回 `DecodeError::Incomplete`。
- `decoder.rs:155-161` 同样处理 completed/failed/incomplete 事件，验证 event/status 一致，但不能区分生成预算终态、过滤终态和服务失败原因。
- `decoder.rs:197-198` 真正“EOF 前没有收到 terminal”也使用同一错误类别。
- `tests/protocol.rs:336-343` 只证明当前实现拒绝缺少 reason 的 incomplete，没有证明合法 max_output_tokens 必须失败。
- Chat decoder 接受 `finish_reason=length`；收到完整协议终止、存在输出且没有其他错误时，请求可成功。输出预算截断在两个协议下的统计人口因此不一致。
- `docs/plugin-runtime.md:137-148` 把协议完成语义交给具体 Plugin，但没有规定所有 Responses incomplete 必须失败。`docs/architecture.md:237-244` 的流式 DONE 表述也过于泛化：Responses 代码通过自己的 terminal 事件结束，而不是普遍依赖 Chat 的 DONE。

合法终态不自动等于“任务回答完整”；HTTP 200 也不自动等于请求成功。压测工具应分别保留协议收取完成、服务/生成终态与场景判定，不能用后一项覆盖前一项事实。

## 成熟工具的实际实现对照

这里检查的是本次比较环境实际使用的本地源文件，不把它们的行为直接当作正确性规范。

| 工具与来源 | 实际行为 | 对本问题的意义 |
| --- | --- | --- |
| AIPerf 0.13.0，本次环境 editable 到 `/Users/zcw/Desktop/workspace/aiperf-main`；该目录不是 Git checkout | `openai_responses.py:431-475` 只在 completed 事件抽取末尾 usage，incomplete 被当作无内容结构事件；HTTP 200 本身不会因为该事件设置 RequestRecord.error。`264-307` 及 `_openai_responses_replay.py:34-60` 又把 incomplete 当作不能继续 chaining/replay 的生成结果 | 已在“HTTP 请求结果”和“能否把回答当完整历史继续”之间作了区别；但末尾 incomplete usage 会漏取，不能照搬其计数/usage 行为 |
| EvalScope checkout HEAD `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`，该文件无工作区改动 | `openai_responses_api.py:128-147` 只有 response.failed 设置 stream_failed；incomplete 不导致 success=False。`50-59` 反向查找响应 payload 中 usage，可读 incomplete 的 usage。`160-170` 非流式 HTTP200 也未按 incomplete 拒绝 | 它的压测成功语义更接近协议请求完成；但同样没有按 incomplete reason 细分，不能证明任何 incomplete 都应计成功 |

源文件 SHA256：

```text
AIPerf openai_responses.py
6fd9832ad5b8b733eb131e7ea72837535c5f839885db7bce97d42a27b5c2f87d
AIPerf _openai_responses_replay.py
19a374bcf14ef28a48e5c9f431296f91e989eb18ead4be76c3a5a21b1194846a
EvalScope openai_responses_api.py
29d05411cf9f0058ddf429e059c1e503855566f32b2e2295c38cd4600ec603d4
```

## 最小修复建议与统计影响

1. **先修事实表达**：Responses decoder 解析并保留 status、受控的 incomplete reason、结构化 error 是否存在/错误码；不保存生成正文或任意错误正文。不再把收到的合法 incomplete/failed terminal 和 EOF 缺 terminal 混成同一原因。事件种类/status 不匹配仍是协议失败，未收到完整 terminal 仍是 IncompleteResponse。
2. **再明确压测成功政策**：建议与 Chat length 对齐，仅当收到了完整 terminal、status=incomplete、明确 reason=max_output_tokens 且 error=null 时，将压测请求视为正常预算终止；生成结果仍明确记录 incomplete/max_output_tokens。`failed`、未知原因、content_filter 等不能被这个窄条件静默放行。若产品选择严格生成完成政策，则必须明确写入合同并统一说明与 Chat length 的差异；测试本身不足以构成该政策。
3. **保持测量边界**：terminal 的原始 bytes 接收时间继续作为协议结束锚点，不改传输打点或延迟公式。reasoning-only 保持 non_text，不生成文本 TPOT/decode 指标；已有 TTFT/ITL 是项目定义的输出事件时间，不能改称可见文本 token 时间。
4. **明确统计变化**：若预算终态从 failed 改成 succeeded，会改变成功/失败数、成功请求分母、成功人口的 token totals、分布及 throughput；这属于测量语义变更，需要同步契约、reader/schema（若新增 typed 字段则按项目规则升级并拒绝旧 schema）、说明与行为测试。既有 SQLite/Parquet 和本次正式矩阵保持原事实，不重写或混合不同版本 Trial。
5. **针对性验证**：补 stream/nonstream、text/reasoning-only、明确 max_output_tokens、content_filter/未知 reason、failed/error 非空、缺 terminal EOF、event/status 不匹配等真实行为边界。矩阵冻结结束后再改 Rust 并运行项目要求的执行器覆盖率、Rust debug/release test、fmt、clippy；不能在当前正式窗口中边跑边改。

## 已授权的一次定向诊断补充

在 SGLang 正式 56 组矩阵和唯一 45 秒 Observation Run 都结束后，执行了恰好一次新的同输入 cap32 诊断。沿用原配置，无 thinking 参数变更，实际构造 366 字节正文，与旧正式 profile.body_bytes 相同；请求 hash 保存在准备 manifest。

外部证据 `.scratch/real-serving-2026-10-28/responses-terminal-probe-once/terminal-diagnostic.json` 明确观察到：HTTP200，event/status 为 response.incomplete/incomplete，incomplete_details.reason=max_output_tokens，error=null；usage input75/output30/total105、reasoning_tokens30、cached0。正常收到 HTTP EOF，未观察到 Chat 的 DONE sentinel，无诊断异常。未保存完整生成正文或凭据，没有重试。

这次新诊断证实了“本工具没有区分合法预算终态”的可复现问题；它是外部定向证据，不是正式 Run，不回填此前两条正式请求未保存的 reason。原始正式失败结果保持原样。生产 Python/Rust 在本次复核期间未修改。
