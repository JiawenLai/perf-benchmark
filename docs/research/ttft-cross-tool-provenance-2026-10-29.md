# 工具间 TTFT：同请求时钟与 send→first-output

日期：2026-10-29。基线 tip `66ad6fa01e5378553bfb7492b08beba7beebaa4d`（#103 RS-8 之后的 master）。

这张卡只回答一件事：已经发表的工具间 TTFT 差，能不能当成同一请求、同一段时间的测量差。答案是不能。CLEAR 指来源可追溯，不是引擎排名，也不是“差距已经消失”。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md`
- Notion：https://app.notion.com/p/40891aaf20ca8119a2d2defcf2010918
- 对照表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、`vllm_seven_tool_results.md`、`sglang_seven_tool_results.md`

公式、单位和分母仍以 `docs/serving-benchmark-metrics.md` 与 `perf_benchmark/plugins/metrics/standard/formulas.py` 为准。本文不改它们。

## 已发表的缺口

2026-10-28 的七工具矩阵是串行、各自独立的 Run。表里的 TTFT / TPOT 是各工具原生均值。对照表已经写明：vLLM bench 在部分 C4 组更低，TPOT 接近，但还没有同一请求的时钟和首输出语义逐段对照。下面八格都是那张表里的已发表均值，单位毫秒，R1 / R2 分开。这里只抄写，不重测，也不把两个均值合成一个新的 TTFT。

| 引擎 | 场景 | perf-benchmark TTFT | vLLM bench TTFT | perf-benchmark TPOT | vLLM bench TPOT |
| --- | --- | ---: | ---: | ---: | ---: |
| SGLang | 随机 C4 | 289.067 / 314.054 | 234.608 / 235.572 | 16.951 / 16.968 | 16.903 / 16.898 |
| SGLang | GSM8K C4 | 156.392 / 133.150 | 72.765 / 70.194 | 16.547 / 16.488 | 16.454 / 16.603 |
| vLLM | 随机 C4 | 259.183 / 266.584 | 209.373 / 208.920 | 17.494 / 17.375 | 17.543 / 17.366 |
| vLLM | GSM8K C4 | 152.785 / 128.637 | 91.355 / 90.727 | 16.753 / 16.795 | 16.781 / 16.755 |

例如 SGLang GSM8K C4 R1：156.392 与 72.765 的差是 -83.627 ms（bench 减本工具）。这是两个已发表均值的算术差，状态是警告。它不是测到的 send→first-output 段，也不能写成 vLLM bench 更快。

TPOT 接近同样不能证明首输出是同一事件。TPOT 从各工具自己的首输出起算。两边的解码段可以接近，同时两边的 TTFT 起点或首输出谓词仍不同。

## 各工具的时钟和首输出

这些是定义，不是 2026-10-28 那批请求上新打的点。已发表矩阵没有记录 vLLM bench 二进制是否包含 #62341，所以那一批的首输出变体保持 `unmapped`。变体之间不相加、不互相改写。

| 工具 | 起点 | 什么算第一次输出 | 与本工具 Trial 时钟 |
| --- | --- | --- | --- |
| perf-benchmark | `request_ns`：请求发出，客户端单调纳秒 | `first_output_ns`：组件掩码非零的第一帧，取传输读到原始字节的时刻。role-only、空 delta、usage、finish、ping、`[DONE]` 不算 | 这就是 Trial TTFT 的两端 |
| vLLM bench | `POST` 前的 `time.perf_counter()`，进程内 | #62341 之前以及 `vllm==0.32.0`：`choices` 非空即可，role-only 和空 content 可以开始。`dcf8158cdc` 之后的 main：无内容的 chat 帧不推动时钟 | 另一个进程。谓词就算对齐，也还不是同一把钟 |
| SGLang bench | bench 进程内的请求开始 | 第一个非空 content 或 reasoning_content | 另一个进程 |
| GuideLLM | 进程内 `request_start` | 第一次非空输出迭代 | 另一个进程 |
| AIPerf | 进程内请求发出 | 第一次内容响应；usage-only 排除。分位数可以包含有资格的失败请求 | 另一个进程 |
| EvalScope（2026-10-13 快照） | 进程内请求开始 | 第一个合格解析块；该快照用非空 `choices`，不要求 content | 另一个进程 |
| AISBench | 进程内请求开始 | 第一条非空、非注释、非 DONE 的 SSE JSON，包含 role-only 和 usage-only | 另一个进程 |

因此：对方报告里的 TTFT 字段，在映射之前不是本工具的 Trial TTFT。映射需要三件事同时成立：同一个请求身份、同一把单调钟、同一个首输出谓词。缺任何一件，结论是 `non_comparable` 或 `semantics_unmapped`，不把两个数相减后叫做测到的段。

## send→first-output 段

可追溯的段只有调用方交出的整数纳秒。

- `send` 与 `first_output` 都在，且后者不早于前者：不透明跨度是 `first_output - send`。这就是该工具自己的 send→first-output。
- 中间点（例如 role 帧）缺了：分解记为 `unobserved`。不补 0，也不用总跨度减去已知部分去填中间。
- 中间点齐全：相邻差之和必须等于不透明跨度，否则拒绝。
- 时钟倒序、或不是整数纳秒：拒绝。不把负数截成 0，不把浮点毫秒当成纳秒。先校验所有已提供戳点的类型及声明顺序；即使其他中间点或端点缺失，已观测的异常也必须拒绝。
- 对方另报一个 TTFT 毫秒数时，它必须和对方戳点算出的跨度一致，否则拒绝。不能用这个毫秒数覆盖戳点，也不能把它写入本工具 Trial。

同一谓词、同一把钟、两端都测到时，两边跨度的差是 `mapped_residual`。差不为 0 时状态是警告。这仍然只是来源结论，不改 TTFT 公式。

`benchmarks/request_correlation.py` 已有同进程诊断戳点。七工具矩阵没有这些戳点。没有戳点就保持未观测。

## 离线与服务

`:30000` 没有服务时，报告是离线 Soft-OK：不新建 run id，不编造 TTFT。端口开着也不自动开一轮 C4；同条件复验如果以后要做，必须使用新的 run id，并且不能回写 2026-10-28 的表。

历史用量和缓存表不改。随机输入的 8529、8192、8160 与 GSM8K 的 1180、1212 继续分列。SGLang Chat 的 `?` 仍表示未报告，不是 0。RS-5、RS-8 已完成也不等于这张卡已完成。

## 复算

```bash
uv run python benchmarks/ttft_cross_tool_provenance.py
uv run pytest tests/performance/test_ttft_cross_tool_provenance.py tests/core/test_code_size.py -q
```

报告里的 `clear` 是 `provenance`，`engine_ranking` 是 false，`formula_changed` 是 false。C4 的 vLLM bench 八格都是 `non_comparable`，残差是 `warn`。
