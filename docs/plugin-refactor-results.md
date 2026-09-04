# Plugin / Hook 重构验收报告

日期：2026-09-03。接口说明已同步当前 Hook 权限。下方保留以 `fd292e7` 为基线的上一轮验收统计；
这些历史测试结果不代表本次改动的验证，本次结果单列在文末。

## 交付范围

八个 Stage 分别定义 ABC，沿用显式注册与 settings_schema。Normalization、Selector、Scheduler
复用公共模板；Executor 移除旧 Factory，提供 HTTP 和 Duplex 执行模板。接口与使用方法见
[Plugin、Hook 与公共执行模板](plugin-runtime.md)。

HTTP 模板统一异步正文准备、aiohttp 收发、接收时间戳、SSE framing、有界解码池与资源释放。
Chat 插件仅承担请求和协议响应解释，保留 JSON/SSE、多模态输入、reasoning、tool calls、usage 与 live continuation。
普通 HTTP 适配器只重载 build_request 和 create_decoder。

Scheduler 模板通过 TurnControl.send/retry/cancel 控制当前 Turn，支持 Session/Attempt 准入、重试、
业务输出计数或首输出后定时控制、预期结果和取消后继续。每次 Attempt 通过 Executor Plugin
重新构造请求；Fact Hook 不参与控制或正式事实处理。

Attempt 通过 `(turn_id, attempt)` 标识，独立保存真实状态、指标、场景计划及触发/决定/执行时间。
Turn 主指标取最终已准入 Attempt，turn_total_duration 包括准备、准入和重试等待。
重试尚未准入时取消，不覆盖上次真实请求测量。已符合预期的失败不能掩盖后续意外失败，未达预期会使上层失败，
同时保留请求实际状态。未执行 Turn 保持 pending，不伪造请求记录。

SQLite 更新为 schema 4 / standard-window-v3，ResultReader 增加 attempt_records，直接拒绝旧文件。
仍只有一个持久化 SQLite artifact，不增加 migration 或兼容路径。

## 上一轮物理行数

包含空行、注释、docstring 和手写 SQL；内嵌 SQL 只计算一次。
纳入 perf_benchmark 入口、app/core/pipeline/runtime/hooks，以及 plugins 注册与所有公共辅助。
具体 Plugin 目录由现有注册表解析；只有这些目录和 corpus 排除。测试、示例、文档、基准脚本不属于生产源码。
公共 HTTP、Duplex、解码与控制实现全部位于生产核心目录。

| 部分 | 基线 | 上一轮验收时 | 变化 |
| --- | ---: | ---: | ---: |
| 入口、app、core | 838 | 866 | +28 |
| hooks | 378 | 41 | -337 |
| pipeline | 2257 | 2559 | +302 |
| plugins 公共部分 | 588 | 696 | +108 |
| runtime | 270 | 1521 | +1251 |
| **核心合计** | **4331** | **5683** | **+1352** |
| 具体 Plugin（排除项） | 4911 | 4555 | -356 |
| corpus（排除项） | 1026 | 1025 | -1 |

上一轮核心距 6000 行上限还有 **317 行**。`tests/core/test_code_size.py` 已进入默认测试，自动检查门槛并输出分项。
未压缩排版，也未把公共执行设施放入具体 Plugin 或测试目录。

Chat 具体插件由 **1038 行降至 507 行**：入口 18、请求组装 165、响应解释 268、上下文辅助 56。
删除其原 runtime.py 及旧 runtime/executor_runtime.py 中转路径。

## 上一轮验证结果

| 验证 | 结果 |
| --- | --- |
| `uv lock --check` | 通过，58 packages |
| `uv run ruff check perf_benchmark tests benchmarks` | 通过 |
| `git diff --check` | 通过 |
| `uv run pytest -q --tb=short --show-capture=no -x` | **322 passed, 11 skipped**，144.71 s，输出无 warning |
| 核心行数测试 | **5683 ≤6000** |
| 当时的具体 Hook 与 Hook 契约 pyrefly 检查 | 0 errors |
| 请求执行、协议扩展、Engine、Metrics 的 `-W error` 分组 | 75 passed |
| 最后补充的场景终态与 core 的 `-W error` 分组 | 21 passed |
| 当时的 OpenQA 流式示例真实 E2E | **1 passed, 1 deselected**，125.31 s；协议参数修改后复核真实 Ollama 30 次请求 |
| `examples/openqa-output-cancel.yaml` | 八个 Plugin 均可解析，Scheduler settings 校验通过 |
| 当时的 OpenQA 非流式示例真实 E2E | **1 passed**，21.69 s；10 次真实请求，全部记录为 non_stream |

默认跳过项为显式启用的真实服务/数据集测试、真实数据集性能测试和高并发性能门槛。
本轮没有新的 C=1000 长稳对比结论；已有默认性能 smoke、队列过载和故障收尾测试包含在全量结果中。

额外的全量 `uv run pytest -W error ... -x` **未通过**：运行到 HF CSV 格式测试时，
HF Datasets 5.0.1 / pandas 3.0.5 的 CSV 读取路径产生 `ResourceWarning: unclosed file`，
在 pandas.io.common.IOHandles.close 的 TextIOWrapper.detach 中暴露。该轮为 94 passed、2 skipped、1 failed。
这是比默认命令更严格的额外检查，不能据默认输出无 warning 宣称所有告警类别都已清零。
本轮未添加 warning 过滤器；测试 fixture 自身的临时文件和网络阻断 socket 关闭问题已修复。

## 关键行为覆盖

- 每个 Stage 继续使用本阶段 mock 输入独立验证；Scheduler 测试不依赖 HTTP/数据库，Exporter 通过 ResultReader。
- 错误 model 与部分输出后断流均可重试；每次 Attempt 重新构造请求，参数修改不泄漏，失败输出不进入重试上下文。
- 准备、准入、执行、重试等待和重试准入中的全局/手动取消都能收尾，保留已准入事实和剩余 pending 状态。
- 不同网络分片触发同一业务输出条件，usage-only 不算输出或 token，首输出前不启动输出后计时器。
- 场景实际状态与判定分离；预期失败后的意外失败、取消结果未达预期、Decoder/Executor 代码异常均不能被场景掩盖。
- HTTP JSON embedding/rerank、multipart 上传及 binary 音频响应通过最小适配器验证；multipart 重试重新打开文件。
- Duplex 握手失败后安全重试；持续连接同时收发；取消停止输入并等待确认；迟到 Attempt 事件被隔离。
- Duplex 缺少取消确认或连接不可恢复时拒绝后续发送；模拟音频播放扣除缓冲耗尽的空档，并按实际消费位置截断。
- mmap PreparedBody 释放、解码过载、writer 故障、部分结果、接收早于解析等现有行为测试继续通过。
- Metrics/Saver 仍各使用 8192 条记录队列、100 条/100 ms 组批和单线程数据库写入；无第三条结果队列。
- 非流式与非文本输出的不可观测 token 延迟保留 unavailable，不补零、不将输出事件当 token。

正式协议插件本轮仍只交付 Chat。embedding、rerank、multipart、binary 和双向音频适配器位于契约测试，
仅定义协议差异；收发、控制、关联隔离、计时和资源生命周期均使用生产模板。

运行依赖下限同步为 Python ≥3.11、aiohttp ≥3.14.1，分别对应 asyncio.timeout/uncancel 与 Payload.close；
aiohttp 沿用工作区已锁定版本。配置、职责文档、旧接口引用和基准脚本已同步更新。

## 当前 Hook 权限与请求构造

仅 run.before_start、trial.before_start 支持 inline 修改 name、metadata；trial.before_start 还支持
request_parameters，并在 runtime 创建前保存到 Trial.parameters.request_parameters。调度参数不可由 Hook 修改。
Session、Turn、Request 执行期间仅发布后台观察事实。请求参数 Hook 保留在 hooks/request_parameters.py，
默认注册为 request-parameters，每个 Trial 开始前执行一次；执行期拦截事件已删除。
未知事件或错误 mode 的配置立即失败，不提供兼容入口。
分发统一使用 emit：两个 inline 事件在同一入口完成 mapping 校验、字段白名单校验和结果合并，
没有订阅者时仍校验。Hook 返回部分字段保留原始输入的其他字段，返回 None 时使用当前输入；后台返回值不参与修改。

静态默认参数通过 Executor settings / request_defaults 配置，Trial 请求参数由 Hook 覆盖；动态请求通过 build_request 的 Turn 和
options["attempt"] 构造。流式/非流式 decoder、usage 开关、fixed/natural 输出约定继续由 Executor 校验。
非流式示例为 [openqa-non-stream.yaml](../examples/openqa-non-stream.yaml)。

## 本次验证

| 验证 | 结果 |
| --- | --- |
| `uv lock --check` | 通过，58 packages |
| `uv run ruff check perf_benchmark tests benchmarks` | 通过 |
| `git diff --check` | 通过 |
| `uv run pytest` | **399 passed, 11 skipped**，192.34 s，无 warning |
| `uv run pytest -q tests/hooks tests/pipeline tests/core/test_code_size.py -W error --tb=short --show-capture=no -x` | **144 passed**，3.07 s |
| `uv run pyrefly check perf_benchmark/runtime/events.py perf_benchmark/pipeline/coordinator.py perf_benchmark/pipeline/trials.py` | 0 errors |
| `uv run pytest -q -s tests/core/test_code_size.py` | **5603 ≤6000** |
| `PERF_BENCHMARK_REAL_E2E=1 uv run pytest -q tests/e2e/test_openqa.py -m real_e2e -W error --tb=short --show-capture=no -x` | **2 passed, 2 deselected**，139.09 s，无 warning |

本次未执行 C=1000 性能守卫，不宣称吞吐或尾延迟提升。默认客户端 smoke 与完整执行、取消、writer
过载测试已通过；两个示例的 mock E2E 均验证 SQLite 中的结果，非流式请求不产生首输出事件。
真实 Ollama `qwen3.5:0.8b` 验证完成 30 次流式请求与 10 次非流式请求；两次 Run 均成功，
非流式示例的全部 Attempt 均记录为 non_stream。结果数据库保存在 pytest 临时目录中。
