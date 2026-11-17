# 单推理入口的前缀预热：实现与验证

本次实现统一通过 `pipeline.executor.settings.base_url` 发送预热和正式推理请求，使用一份 YAML、一次 Run。实现与本轮回归完成；此前覆盖率全量运行留下的 C1000 请求完整性失败尚未查明原因，继续交付草稿 PR，暂不合入。没有进行实机 GPU 压测。

## 行为

| 项目 | 当前实现 |
| --- | --- |
| 推理入口 | 只有 Executor 的服务 URL；删除 `cache_warmup.destinations` 和 `ExecutorTrial.preparation_base_url`，旧配置明确报错 |
| 前缀副本 | 输入优先、再展开重复次数；A、B 两条输入配 `repeats: 2` 得到 A,A,B,B |
| 预热并发 | `cache_warmup.concurrency` 独立设置，范围 1–32，不绑定 DP 数或正式并发 |
| 预热数据 | 复用既有 `dataset`、`token_prefix`、`first_turns` 路径，不绑定 GSM8K 或 SWE |
| 输入一致性 | `token_prefix` 从正式请求的实际 token IDs 提取；独立数据集可直接读取同一批已有预热输入 |
| 已展开的数据 | 已有 A,A,B,B 输入使用 `repeats: 1`，不额外去重或放大副本数 |
| 输出预算 | `token_prefix` 使用 1；独立数据集通过 `max_tokens: 1` 配置；`first_turns` 保留完整首轮预算 |
| 缓存身份 | 缓存预热和正式初始 cycle 共用 salt；可选普通服务预热仍使用独立域 |
| 监控入口 | 只用于 GET 指标采集，不接收就绪检查、render 或推理请求 |
| 计量边界 | 预热结束后才开始正式 Trial；预热请求不加入正式 Attempt/Turn 和 token、延迟、吞吐统计 |

Chat 的精确 token 前缀预热可以使用同一服务上的 render 与 Completions API；不同协议路径不意味着不同服务地址。并发时保证 worker 领取任务的展开顺序，不承诺网络到达、完成顺序，也不增加逐前缀完成屏障。

客户端记录计划、尝试、成功次数以及至少成功一次的输入位置数 `covered_inputs`。这不代表每个 rank 都处理过每种前缀，也不代表 KV 仍驻留。实际路由与驻留保持 `unverified`，等待服务端证据。

## 使用

可运行模板：

- [独立 Chat 前缀池与正式数据](../../examples/corpus/cache-warmup-dataset.yaml)：A、B 两个前缀，重复 2 次，预热并发 4，输出预算 1；正式并发独立设置。
- [从正式 token 输入提取公共前缀](../../examples/corpus/cache-warmup-token-prefix.yaml)：四种实际前缀，重复 2 次，预热并发 8。

与 AISBench 做严格数据对照时复用同一批输入。两个工具使用相同 seed 不保证两个不同生成算法产生相同内容；本次没有复制其 GSM8K 生成器。可先保持相同副本数、输出预算和并发，再单独提高预热并发。真实耗时收益和 rank 缓存状态是否退化尚未测量。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| 最终相关 Python 回归 | 169 passed，37.53 秒，无警告 |
| 此前全量 Python + Executor 覆盖率 | 4189 passed、1 failed、63 skipped、2 deselected；1006.53 秒 |
| 增加比例参数后的全量 Python 默认回归 | 4234 passed、63 skipped、2 deselected；819.22 秒，无警告 |
| 补全参数参考后的全量 Python + Executor 覆盖率 | 4233 passed、1 failed、63 skipped、2 deselected；927.27 秒；覆盖率 97.10% |
| Executor 语句与分支覆盖率 | 97.10%，满足配置的 95% 门槛 |
| Stateful CLI mock | 9 个场景通过，包括均衡路由、粘性路由、缓存淘汰和监控缺失 |
| 前端全量 | 491 passed，42 个文件 |
| 前端生产构建 / TypeScript | 通过 |
| 核心行数测试 | 21 passed；核心 13,110 行，比基线减少 62 行，仍高于既有软限制 |
| 锁文件、相关 Ruff、diff 格式 | 通过 |
| 实机预热速度、GPU 服务验证 | 未执行 |
| GitHub Actions | 仓库没有 workflow；不声称 CI 通过 |

Mock 检查 C1/C2/C4 在途并发、输入内容与副本次数、共享 salt、正式输出预算、取消/失败清理、归档事实，以及监控地址不参与推理。相同客户端请求计划在均衡与粘性路由下分别得到全部命中与部分命中，验证了客户端不能替服务端证明 rank 覆盖。

## 全量失败与后续固定对照

全量失败用例为 `tests/runtime/test_client_overhead.py::test_calibration_records_complete_measurements[1000-1000]`。1000 个测量请求中，服务端记录 978 个，22 个返回 `TransportError`。失败发生在请求完整性断言，**不是**已记录的 C1000 时延预算超标，不能按那个例外忽略。

随后只执行了以下固定对照，没有重跑全量直到通过：

| 对照 | 结果与边界 |
| --- | --- |
| 基线 harness / 当前 harness 各一轮 | 两边源码完全相同，使用同一原生扩展；各 1000 个请求全部完成，TTFT/ITL 样本完整。该校准不经过本次修改的应用层预热，不能据此确认原失败根因 |
| 新预热场景后运行完整校准测试文件，启用覆盖率 | 111 passed、2 failed。一项原有取消测试比较了不同计时起点；另一项 C1000 请求完整性断言出现 17 个 `TransportError`，尚未进入源端口释放断言 |
| 未改动基线 checkout 的校准测试文件，启用 coverage | 28 passed；coverage 因指定的 Python Executor 模块未被该原生测试导入而给出诊断警告。这不是完整 Executor 覆盖率验收，也未复现传输失败 |
| 修正取消测试后运行最终相关回归 | 169 passed。测试改用受控时钟，精确验证指标采集等待 25 ms 与取消清理 5 ms，断言合计 30 ms；生产计时公式未修改 |

未改动的基线是 `e73e422e8d2ac0c8dc5d40e736dfce8210ec5266`，其 tree 与当时 master `f7953e32f28af5e01e0918d965b79a1f254ab0e0` 相同。本次没有修改校准 harness、校准测试或 Rust 源码。现有证据不足以把传输失败归因于新预热、校准 mock 或系统环境，故保留失败并暂缓合入。

原始本地日志保留在隔离 checkout 同级的 `/tmp`，均未纳入 Git：

- `perf-single-endpoint-full-20261117.log`
- `perf-single-endpoint-c1000-control-20261117.log`
- `perf-single-endpoint-integrity-order-20261117.log`
- `perf-single-endpoint-baseline-c1000-20261117.log`
- `perf-single-endpoint-final-focused-20261117.log`
- `perf-single-endpoint-frontend-20261117.log`
- `perf-single-endpoint-build-20261117.log`
- `perf-single-endpoint-mock-20261117.log`

## 格式与交付边界

准备阶段事实改为单入口字段，artifact schema 从 23 升到 24；旧 schema 直接拒绝，不提供 migration。正式 measurement contract 与指标公式不变。原共享工作区及其未提交改动保持原样，代码在隔离 checkout 的 `codex/single-endpoint-warmup` 分支交付。

## 补充：公共前缀比例配置

离线定长 `tokenid` 配方现在接受 `shared_prefix_ratio`，与已有 `shared_prefix_tokens` 二选一；同时配置立即报错，包括显式填 0 的情况。两者也不能和 `target_prefix_hit_rate` 混用。

`input: 10000` 配合 `shared_prefix_ratio: 0.9` 或 `"90%"`，得到 9000 个公共前缀 ID 和 1000 个随机尾部 ID。计算按十进制比例向下取整，不进行冷启动补偿；设置 `block_size` 时沿用整数倍校验。比例表示输入结构，不证明服务端缓存命中率。

manifest 记录请求比例和最终整数长度。相同 seed、相同其余参数下，比例配方与等价的显式 token 数配方产生相同 Parquet 正文；原始 token-ID 和解码文本交付均覆盖。示例见 [prefix-ratio.yaml](../../examples/corpus/prefix-ratio.yaml)。

验证先观察到 41 项新行为测试失败，再实现并通过这 41 项；生成、缓存、预热 mock 与核心行数回归为 320 passed、34 skipped。随后为新增代码执行一次 `uv run pytest -q --tb=short`，结果为 4234 passed、63 skipped、2 deselected，无警告；锁文件、相关 Ruff 和 diff 检查通过。这次默认回归不启用 Executor 覆盖率，不能替代此前失败的原因分析，也不改记原失败结果。

本地日志为 `/tmp/perf-shared-prefix-ratio-{red,green,regression,full}-20261117.log`，未纳入 Git。本参数修改不增加 Run 内数据生成或自动读取 manifest 的配置绑定，也不修复独立记录的可选缓存隔离限制。

## 补充：全参数参考与合并前检查

保留原文件名 `examples/config-reference.yaml`。按实际解析器补全 Run、81 个 Stage Plugin、离线数据配方、实验/比较及公开 CLI 参数，列明默认值、范围、互斥条件与入口边界；不把外部服务的开放参数字典声称为固定枚举。57 个 Normalization 配置示例逐个通过注册表中的真实 settings parser；主 Run 配置、Observation、响应检查配置可解析，92 项指标和 52 个 Hook 事件目录与源码一致。锁文件与 diff 检查通过。

合并前执行一次完整 `uv run pytest --cov --cov-config=tests/executor/coverage.ini -q --tb=short`：4233 passed、1 failed、63 skipped、2 deselected，927.27 秒，Executor 覆盖率 97.10%。仍失败于 `test_calibration_records_complete_measurements[1000-1000]`：测量请求中 1 个 `TransportError`，服务端记录 999/1000；不是时延预算失败。日志保留 `/tmp/perf-config-reference-full-20261117.log`。这次文档修改未更改校准 harness、测试或执行代码，失败原因继续单独核查，不能把上一轮默认回归通过当作本轮覆盖率回归通过。
