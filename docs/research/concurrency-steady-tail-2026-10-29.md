# 高并发、长稳态、尾延迟：预定同条件验收诚实

日期：2026-10-29。基线 tip `26cfc87866c68aaf0d750c4b033c8b7178be7448`（#108 RS-10 之后的 master；该提交的 git 父提交是 #106 `b8825c850ca8a8cbedb569dd06d878216de4c72d`）。Wave-2 Eng 顺序第 5 张，在 RS-1、RS-3、RS-9、RS-10 之后。

这张卡只回答一件事：2026-10-28 这批 C1/C4、每组 16 请求、两次重复的样本，能不能当成 C1000、GPU 饱和或稳定 p99。CLEAR 键是 `concurrency_steady_tail`。`clear_means` 是 scheduled same-condition acceptance honesty。Researchy CLEAR∥QA Mac 可以按本仓库的契约重跑。`clear_does_not_mean` 是 `small-sample=C1000/p99 or invent rankings`。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-29-rs11-concurrency-steady-tail.md`
- Notion：https://app.notion.com/p/40891aaf20ca817caea4cd2e84998147
- 对照表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、对照表未解决问题行，以及同目录里的并发/尾延迟边界：`README.md`、`sglang_seven_tool_results.md`、`vllm_seven_tool_results.md`、`natural_eos_control_results.md`

公式、单位和分母不在这张卡里改。2026-10-28 的对照表不改。ProtocolError 不放宽。

已发表摘要保持为：本次仅 C1/C4、16 请求、两重复。还缺的是：固定空闲压测机上的预定同条件验收；不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论。

## 这批样本是什么

对照表写明 C1/C4 分别表示并发上限 1/4。每个负载是固定随机文本 16 条，以及 GSM8K 官方 test 前 16 条；各负载测 C1、C4，两次独立重复。每引擎预定 56 组、896 个测量请求。896 是这些 16 请求小组的计划合计，工具串行执行。它不是并发数，也不是一次长稳态尾延迟样本。

| 已发表事实 | 值 | 是不是高并发 / 长稳态 / 稳定 p99 |
| --- | --- | --- |
| 并发上限 | C1 与 C4，即 1 与 4 | 否 |
| 每组请求 | 16 | 否 |
| 重复 | 2 | 否 |
| 计划合计 | 每引擎 56 组、896 个测量请求，串行小组 | 否，不能当成并发或尾部样本 |
| C1000 实时校准 | 本批未运行 | 否，没有 C1000 通过 |

Soft-OK 文案是 `small_sample_not_fleet`。预定验收状态是 `scheduled_acceptance_pending`。验收字段是 `not_yet_accepted`。`c1000_passed`、`gpu_saturated`、`stable_p99` 都为 false。`p99` 为空。这不是把失败涂绿，也不是宣称已经通过。

同目录里的原句保持原样，标签器只核对它们还在：

- 对照表：不能证明饱和吞吐、稳定 p99 或高并发能力。
- SGLang 七工具：两次重复、每组 16 请求适合验证功能与口径，不能证明 GPU 饱和能力或稳定尾延迟。
- vLLM 七工具：每组 16 请求与两次重复适合查功能、完整性、口径，不能证明 GPU 饱和能力或稳定 p99。
- 自然 EOS 补充：每组 16 请求、两次重复不证明 GPU 饱和或稳定 p99。
- 目录说明：不做实时客户端 C1000 性能校准。该矩阵验证功能和低并发行为，不能证明 GPU 饱和能力或稳定 p99。
- 总报告：此次未运行与任务无关的 C1000 实时校准，未声称严格客户端性能无回归。不据小样本给引擎或工具排性能名次。

仓库里另有客户端 C1000 预算和本机门槛记录。它们不是这批服务矩阵。本标签器不读取那些数字，也不把它们写成这张卡的 p99 或已通过。

## 还缺的验收

`required_acceptance` 指向固定空闲压测机上的预定同条件验收。角色是 `required_not_measured`。它要求事先排定、同一条件、固定空闲压测机。`appointment_recorded`、`measured`、`executed` 都为 false。指出这个契约，不等于已经跑过，也不填写任何 p99。

调用方如果把这批小样本外推成 C1000 或 p99 排名，改写成别的并发、请求数或重复次数，或把 896 当成并发，标签器拒绝，理由是 `small_sample_extrapolation_forbidden`。拒绝结果里不保留 p99，`c1000_passed` 仍为 false。

调用方如果写上 p99 数字、p99 排名或谁的尾延迟更快，理由是 `invented_p99`，数字不进入结果。把本批写成已经通过 C1000、已经证实 GPU 饱和、或已经得到稳定 p99，理由分别是 `invented_c1000`、`invented_gpu_saturation`、`invented_stable_p99`。已发表的否定句，例如「不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论」，仍是 Soft-OK，不会被当成宣称通过。

只打「已经测过预定验收」的旗，而本标签器并没有执行那次验收，理由是 `acceptance_not_executed`。这张卡不靠调用方自报的数字变绿。

## 服务没开时不补数

- 不传服务地址，或 `:30000` 连不上：`offline`，Soft-OK。不写 p99，不写 C1000 通过，不写 GPU 饱和，不启动高并发机群。
- 端口开着：`live_contrast_not_executed`。不自动开一轮高并发 fleet 来把卡涂绿。
- 明确没有复现预定验收：`not_reproduced`。不补 p99，不补 C1000。

`.scratch/real-serving-2026-10-28/` 下的证据目录不被这张卡读取，也不补写里面的数值。

## 不关闭、不重做

RS-1、RS-3、RS-9、RS-10 完成，不关闭 RS-11。一批 C1/C4 不是机群高并发验收。dig、homepage、#91、RS-2、RS-6、embedding/rerank、RS-12 不在这张卡里。公式不改。ProtocolError 不放宽。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。

Eng 在 Researchy CLEAR∥QA Mac 双绿之前保持 HOLD，不 squash；双绿之后再钉 sha。本变更不代替那两次审查，也不合并。

## 复算

```bash
uv run python benchmarks/concurrency_steady_tail.py
uv run pytest tests/performance/test_concurrency_steady_tail.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `concurrency_steady_tail`。`clear_means` 是 `scheduled same-condition acceptance honesty`。`clear_does_not_mean` 是 `small-sample=C1000/p99 or invent rankings`。`batch.verdict` 是 `small_sample_not_fleet`。`scheduled_acceptance_status` 是 `scheduled_acceptance_pending`。`acceptance` 是 `not_yet_accepted`。`c1000_passed`、`gpu_saturated`、`stable_p99`、`ranked` 都为 false。`p99` 为 null。

## W3-7 不在这页

2026-11-03 的 Formal 重测是另一张卡，写在 `docs/research/concurrency-steady-tail-live-2026-11-03.md`。这页仍是 RS-11 Soft-OK。它不是那张 Formal 的证明，也不改上面的已发表事实。
