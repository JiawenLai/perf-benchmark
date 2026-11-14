# 缓存预热与原始代码的效果对照

2026-11-14。本次把“原始代码”分别按最初引用的 AISBench 项目和我们修改前的版本验证。

本报告的实验针对首次缓存预热实现。随后新增的重复、并发与显式目的地能力另见[本轮验收](cache-warmup-evidence-delivery-2026-11-14.md)，不将旧版单遍路由结论当成新增配置的效果结论。

**结论：不能认定与 AISBench 整体效果一致。精确 token 前缀在最终输入、缓存域、可复用块和路由等条件对齐时，mock 正式窗口的逐请求本地命中计数一致；完整首轮和多 DP 预热策略存在已复现差异。关闭新增缓存预热后，我们修改前后的七组已测行为一致。**

## 版本与方法

| 对象 | 固定版本 / 运行方式 |
|---|---|
| AISBench 包装项目 | `rayn-zzz/aisbench_auto_tools_prefix`，`ac06bd619726663ac8c7b0c84c9b3cdbb041b062`；本次联网确认仍是最新提交 |
| AISBench 请求体构造 | 本地 `AISBench/benchmark`，`0317fdeec7d0fe186657e9d843cb4a6a860731ca`。包装项目未锁定该依赖版本，本次显式固定它 |
| 我们的实现 | `a4e2cb6b9329aca522c6a5126f046ff826ff840d` 加当前未提交的缓存预热改动 |
| 我们修改前 | 将同一 `a4e2cb6b` 用 `git archive` 解到临时目录，与当前工作树分别在子进程加载；确认包路径不同，复用相同且未修改的原生扩展 |

新增可重放入口：[benchmarks/cache_warmup_equivalence.py](../../benchmarks/cache_warmup_equivalence.py)。从固定源码编译执行上游原样的 `create_multi_prefix_dataset`、`write_data`、`prefix_test` 控制分支和 AISBench `get_request_body`。输入抽样替换为固定样例，外部 AISBench 进程边界替换为串行 HTTP 发送；当前实现走真实 Loader → Normalization → preparation → Rust Executor → Metrics → SQLite。参与执行的上游文件须与固定提交逐字一致，并记录 SHA-256。

**没有运行完整 AISBench CLI，没有真实 vLLM、GPU、模型 tokenizer 或性能测量。** 上游预热并发参数只被记录，HTTP 顺序在测试中固定；没有验证其实际调度器或非零正式速率。计数算法另外通过两台真实 loopback HTTP exporter 做独立差分。实验支持源码函数和客户端语义的有限结论。

## 1. 正式窗口的缓存命中对照

两边使用空缓存、相同的 4-token LRU mock 和充足容量。Chat 测试模板是明确的角色、正文和结束标识；token-prefix 用例把该模板的最终 ID 序列作为 Completions 输入。因此“最终输入一致”是主动构造并逐条检查的前提，不能外推为真实 Chat → Completions 自动等价。

下表均为 **mock 本地命中 token / 正式查询 token**。准备请求不计入分母。

| 场景 | AISBench 原始函数 | 我们 | 结论 |
|---|---:|---:|---|
| 单 rank，最终输入及可复用前缀对齐 | 48 / 84 | 48 / 84 | 逐请求计数 `[12,12,12,12]` 一致 |
| 相同 Chat 正式数据，改用 `first_turns` | 48 / 84 | 64 / 84 | 原始值 `[12,12,12,12]`，我们为 `[20,20,12,12]`，完整首轮预热内容更多 |
| 三 rank，注入能分散预热请求的路由 | 72 / 126 | 36 / 126 | 上游每个前缀复制三次，我们每组一次，候选前缀覆盖不同 |
| 三 rank，所有准备请求偏向同一 rank | 32 / 126 | 32 / 126 | 上游复制三次仍未把另外两个 rank 预热；两边计数相同不代表全节点已热 |

数字可独立核对：正式输入为 21 个 mock token，与短预热请求实际共享 15 个 token，完整 4-token 块只能复用 12 个。完整首轮则可复用 20 个。冷 rank 收到第二组内容时仍可能命中首个 4-token 角色块，因此部分请求的命中为 4，不能把“该内容前缀没预热”一律写成零命中。

上游缓存预热的输出预算全部为 1；我们的 `token_prefix` 同样为 1，而 `first_turns` 在本例保留正式预算 3。上游 DP=3 时缓存预热请求为 6 条，我们为 2 条。我们还额外执行 1 条独立缓存域的服务预热。表中只比较正式窗口的本地命中，没有声称准备成本、驻留、并发填充、吞吐或延迟一致。

## 2. 造成差异的具体语义

| 维度 | 原始 AISBench 包装代码 | 当前实现 |
|---|---|---|
| 输入 | 前缀与后缀分别生成文本，再拼接成正式问题；使用单条 user Chat 消息 | `token_prefix` 严格截取原始整数 ID；`first_turns` 保留完整首轮 |
| 请求数量 | 每个前缀重复 `dp` 次 | 精确前缀按实际 ID 去重后每组一次；完整首轮按 N 个 Session 取首 Turn |
| 准备并发 | `dp=1` 时为 `prefix_num`，否则为 `dp` | 准备请求串行 |
| 输出预算 | 短前缀统一 1 token | 精确前缀为 1；完整首轮保留原预算 |
| 缓存身份 | 默认模板不传 salt，受服务既有缓存状态影响 | 要求 salt；服务预热独立域，主动预热与正式 cycle 0 同域；后续 Trial/cycle 按原规则隔离 |
| 观测窗口 | 前缀和正式阶段分别做差分 | 正式基线在所有准备完成且 runtime 关闭后抓取；准备摘要独立保存 |

这些差异直接来自[前缀生成与 DP 复制](https://github.com/rayn-zzz/aisbench_auto_tools_prefix/blob/ac06bd619726663ac8c7b0c84c9b3cdbb041b062/generate_dataset.py#L255-L295)、[预热与正式阶段](https://github.com/rayn-zzz/aisbench_auto_tools_prefix/blob/ac06bd619726663ac8c7b0c84c9b3cdbb041b062/aisbench_test.py#L418-L456)及[原始请求模板](https://github.com/rayn-zzz/aisbench_auto_tools_prefix/blob/ac06bd619726663ac8c7b0c84c9b3cdbb041b062/default_api.py)。本轮验证保留了这些设计差异，未改动生产实现。

生成器还做了独立反例验证：调用原样上游函数，使用本地微型 BPE。12-token、50% 前缀样例原本共享 6 个 token；只增加一条拼接边界的 `B + S` 合并规则，文本完全不变，首条正式输入变为 11 个 token，与预热共享 5 个。说明生成阶段的文本前缀比例不能直接当作最终 token 命中率。变长 100% 分支的样例目标长度为 `[10,9,13,14,12,13]`，原始代码实际写出六条长度 14 的数据；当前实现没有复刻此生成分支。此反例使用合成 tokenizer，不代表特定真实模型的命中数字。

## 3. 缓存计数算法的差分

两台 exporter、三个 engine，使用原始 AISBench 抓取/计算函数和我们的正式 capture/finish 路径。

健康快照下逐序列分子、分母一致：本地合计 **105/250 = 42%**，Connector 合计 **50/140 ≈ 35.71%**。后者是测试脚本对我们的 Connector 诊断行求和，不是新增正式指标。

| 边界 / 故障 | AISBench 输出 | 我们输出 |
|---|---|---|
| 一个目标返回 503 | 对剩余目标给出 `ALL_PODS`：85/200 | 保留健康目标，整体标记不可用及覆盖 1/2 |
| 一个目标没有 Connector 指标 | 该目标本地计数也被跳过：85/200 | 本地完整 105/250；Connector 单独标记覆盖 1/2 |
| 本地 counter 回退 | 包含负差分，合计 70/165 | 标记 counter reset，整体不可用 |
| engine 不变、model 改变 | 继续按 engine 相减 | 完整序列身份不匹配，标记不可用 |
| 同 engine 存在两个模型 | 后一条覆盖前一条，样例 90/230 | 分模型保留，样例 110/280 |
| 零查询 | 显示 0.00% | 保留 0/0，rate 为 null |
| 两次 GET 间计数增长 | 分子、分母来自不同 GET，样例 113/250 | 一次 GET 同时取该端点计数，样例 105/250 |

另有 engine 集合变化用例；共九组差分均通过预期断言。这些故障场景**不应要求数值一致**：我们保留 unknown/unavailable 和完整统计分母。源码依据为[上游抓取及汇总](https://github.com/rayn-zzz/aisbench_auto_tools_prefix/blob/ac06bd619726663ac8c7b0c84c9b3cdbb041b062/aisbench_test.py#L146-L275)和[原始计数器读取](https://github.com/rayn-zzz/aisbench_auto_tools_prefix/blob/ac06bd619726663ac8c7b0c84c9b3cdbb041b062/cal_prefix_hit_rate.py)。

## 4. 我们修改前后的回归对照

配置不包含 `application.preparation.cache_warmup`。每个版本均收到 **56 条推理请求**并持久化 **46 个正式 Turn**。

| 场景 | 正式 Turn / 全部推理请求 | 前后结果 |
|---|---:|---|
| 无服务准备，Chat live / none | 9 / 9 | 一致 |
| 无服务准备，Completions / salt | 5 / 5 | 一致 |
| 原服务准备，Completions / salt，多 rank | 5 / 7 | 一致 |
| 原服务准备，Chat live / salt | 9 / 11 | 一致 |
| 原服务准备，Chat recorded / marker | 9 / 11 | 一致 |
| 原服务准备，Chat live / marker | 9 / 11 | 一致 |
| 第二条服务预热 HTTP 503 | 0 / 2 | 一致；成功 1 条，零正式请求及零观测抓取 |

覆盖实际正文、历史、输出预算、salt/marker 分组关系、后续 cycle、路由、mock 命中、持久化 Turn/Attempt 事实与正式计数。随机身份按关系归一化；时钟存在性与先后顺序对照，耗时数值不作相等判定。七组都开启了显式 metrics targets，“无服务准备”不等于没有指标观测。

## 验证与复现

- 七组修改前后对照、九组计数差分、四组预热命中对照均完成；四组命中对照中两组相同、两组不同，均符合独立 oracle。
- 本轮定向回归：`90 passed in 15.87s`，覆盖 preparation、新缓存 E2E、prefix parser 和 metrics observation。
- 新脚本 Ruff 与 `git diff --check` 通过，最终隔离运行 stderr 为空。没有为本次验证重跑无关全量性能校准。
- 新增复现脚本和本报告，生产实现保持上轮版本，未 commit 或 push。

先准备上述两个固定版本的源目录，再从仓库根目录执行：

```bash
HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 uv run --no-sync python -m benchmarks.cache_warmup_equivalence \
  --upstream /tmp/aisbench-prefix-equivalence.d09RAj \
  --aisbench /Users/zcw/Desktop/workspace/benchmark
```

`--upstream` 和 `--aisbench` 可改为对应固定提交的其他 checkout。脚本验证版本与参与执行文件内容，使用独立临时输入、结果和封存目录。

本工作区的原始证据位于 `.superpowers/sdd/2026-11-14-cache-warmup-equivalence/`：`wire-evidence.json`、`baseline-evidence.json`、`counters-evidence.json`、`upstream-probe.json`；配套有三份独立审查报告、重放脚本、日志及早期 fixture 校正记录。独立方法复查确认：没有破坏上述有限结论的阻断问题。

若验收目标是“真实 AISBench 与当前实现获得相同的命中率、吞吐和延迟”，还需同一模型与 tokenizer、相同最终 token、服务缓存初态、有效输出预算、DP 路由和负载窗口下的实机对照。当前证据尚未覆盖这一目标。
