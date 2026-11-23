# Cache 隔离真实验证

`cache_validation.py` 验证现有 `cache_isolation: none / salt / first_turn_prefix`，不改隔离合同。它以成功的 `openai-messages` / `openai-chat` 比较配置为输入，明确选择 `--protocol chat` 或 `--protocol responses`，复用实际应用入口，每个 case 独立 Run，正式事实通过 `ResultReader` 读取。

两个明确协议分支分别生成 messages 或 input 消息，system/user 内容相同；Chat 配对 openai-messages/openai-chat，Responses 配对 openai-responses/openai-responses。Responses 使用 max_output_tokens=16；store=false 由现有 Executor 拥有并注入，离线真实 build_request 断言实际 wire 的 store 为 false。该字段由协议固定，Hook 参数禁止覆盖。两个协议必须使用不同结果目录，独立呈现；Responses 不是 Chat 缺失 usage 时的自动 fallback。

| 场景 | 数据集和调度 | 期望作用域 |
| --- | --- | --- |
| `cross_cycle` | 一条 Session，stop 4，耗尽后 cycle；重复两 Trial | salt/marker 每个 cycle 更换，也跨 Trial 更换 |
| `same_cycle` | 四条不同 ID 的同正文 Session，stop 4，不循环；重复两 Trial | 同 cycle 共享 salt/marker；跨 Trial 更换 |

每个场景执行三个 mode，共 **6 Run、12 Trial、48 次正式请求**；并发 1，输出最多 16 tokens，尊重自然结束。正文是成功随机负载首条 user 的四次确定性拼接，外加固定 system。实际输入数量以服务 usage 为准，不称其固定为 512 或 2048 tokens。`first_turn_prefix` 注入首条 user，system 不变，因此可能保留较短的公共模板/system 缓存。

`prepare` 不发 HTTP。它构造六份配置、两个数据集，并实际调用 Executor `build_request` 验证 hash 与作用域。离线证据保留 wire/user/system/body 的 hash、salt/marker 的 hash 和发送事实；不把正文或 identity 原值写进正式 SQLite。

```bash
uv run python benchmarks/real_serving_validation_2026_10_28/cache_validation.py prepare \
  --config /absolute/successful-ours-case/Run.yaml \
  --protocol chat \
  --engine sglang --engine-version 0.5.20 \
  --deployment-id ACTUAL_CACHE_ON_IMAGE_AND_LAUNCH_IDENTITY \
  --reset-method POST --reset-path /flush_cache --reset-success-status 200 \
  --output /absolute/ignored-artifacts/sglang-cache
```

Reset 参数必须先在对应实际服务版本核实。vLLM 使用其已确认的 `POST /reset_prefix_cache` 和实际成功 HTTP 状态。脚本不探测其他 reset 路径、不忽略 reset 失败、不自动重试。

正式比较和 Observation Run 均结束、服务明确启用 prefix/radix cache 并开启 cached usage 报告后，才运行：

```bash
uv run python benchmarks/real_serving_validation_2026_10_28/cache_validation.py run \
  --prepared /absolute/ignored-artifacts/sglang-cache
```

每个 Run 前 reset 一次；reset 前与 reset 后，原生 running/queue 两个 gauge 必须都报告且全部为零，缺失或非零立即中止，不发送该 case。两 Trial 之间不 reset，这样才能检查跨 Trial 作用域。保存实际 `/v1/models`、reset 响应、服务 `/metrics` pre-reset/before/after 原文与采样时间、SQLite/Parquet、完整 ResultReader Turn/Attempt 以及正式 `token_cache_*` / `total_cached_tokens`。服务 counter 只是另存的诊断事实，不能替代每请求 usage。

判定分别列 transport 与 cache effect：

- 两 Trial 各四个成功 Turn 和 Attempt 才为 transport passed。
- 缺 `cached_tokens`、Attempt 与 Turn usage 不一致、或 `none` 无真实正命中，cache effect 一律 `indeterminate`。
- 未上报的 `cached_tokens` 保持未观测。`observed_cached_token` 只保留显式非负整数；缺失、`?`、空值和非整数不会变成 0。显式 0 仍是已报告未命中。
- `reverify_cache_effect` 是 RS-7 之后的 Soft-OK 复验：仅当该 case 与 `none` 基线的 transport 都已成功，两 Trial 的原始 `fully_observed` 均为 true，且逐请求 Attempt/Turn cached tokens 都是已观测整数并相互一致时，才沿用正对照和隔离判定。transport 仍失败、原完整性检查未通过、任一 cached token 缺失或两组不一致，复验保持 `indeterminate`，不把历史协议失败矩阵升格为通过。
- `cross_cycle/salt` 检查新作用域的请求是否仍复用 token；`first_turn_prefix` 只报告相对 `none` 的减少，不要求固定 system/template 公共前缀也归零。
- `same_cycle` 要求每个 Trial 的后续请求 cached tokens 超过其首请求，避免把未变 system/template 的固定命中误判为用户正文复用；另检查第二 Trial 首请求相对已经暖好的 `none` 减少。仅“请求发送了 salt/marker”不是缓存效果证据。
- 不使用 TTFT、E2E 或吞吐推断 cache hit。原生缓存 counter、正式 token_cache 指标与 usage 都保留各自口径，不混合成另一套正式公式。

Qwen3.5 的 hybrid GDN 架构与服务版本可能影响跨请求缓存支持。即使启动开关已开启，没有正基线也不能断言本工具的隔离有效。SGLang 需核实并启用 `--enable-cache-report` 才能获得 cache usage；参考 [NVIDIA AIPerf vendor usage 文档](https://docs.nvidia.com/aiperf/v0.11.0/reference/vendor-usage-field-reference) 与 [NVIDIA SGLang playbook](https://build.nvidia.com/playbooks/sglang/instructions)。
