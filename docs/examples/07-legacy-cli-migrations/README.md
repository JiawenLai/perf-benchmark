# 旧版 dynamic 场景迁移

这里专门收录旧版命令和新版配置的对应关系。旧版命令作为可追溯参考保留；新版请优先用 TOML 校验后再运行。

| 场景 | 旧命令参考 | 当前 TOML | 当前启动方式 |
|---|---|---|---|
| OpenQA 问答 | `openqa-legacy-command.sh` | `openqa-question-answer.toml` | `openqa-matrix-current.sh` |
| SWE-bench AI Coding | `swe-bench-legacy-command.sh` | `swe-bench-ai-coding.toml` | 直接 `run --config` |

## OpenQA 问答场景

旧版是一条 `dynamic` 命令，同时把并发数和请求数作成矩阵传入。当前配置使用一个 Run 内的 5 个 Trial 保留 `1->10、2->20、4->40、8->80、16->160` 关系：
`selection.measured_count_multiplier=10` 表达数量，`selection.measured_allocation="disjoint"`
分配互不重复的数据段。`openqa-matrix-current.sh` 只负责启动这一个 Run。

```bash
chmod +x openqa-matrix-current.sh
./openqa-matrix-current.sh
```

## AI Coding / SWE-bench 场景

旧版 `--per-user-replay` 不是普通请求固定并发：它按 `token_name` 分组，同一用户内按
`created` 串行发送，不施加 think time；不同用户最多同时激活 12 个。当前配置精确映射为：

- `dataset.builder.kind = "conversation-trace"` 与 `allow_user_key_fallback = true`：按 `token_name` 建会话；
- 不配置 `idle_gap_seconds`：同一用户不会因时间间隔被拆成多个会话；
- `selection.orderer.kind = "historical-start-time"`：会话按各自最早历史时间排序；
- `fixed-active-sessions.active_sessions = 12`：对应旧 `--max-concurrency 12`；
- `think_time.kind = "zero"`：同一用户上一请求结束后立即发送下一条；
- `context.kind = "recorded"`：每条请求使用数据集中已经记录好的完整 messages；
- `duration_s = 1200`：对应旧 `--max-duration 1200`。

提供的 `swe_bench_openai_new_matched_v6` 目录本身正好包含 9600 条记录，因此
`selection.selectors = [{kind="all"}]` 保留该目录的全部候选。如果目录中混入额外记录，
应先生成只包含目标 9600 条的独立数据目录；不要把 request 数误写成 conversation unit 的
`selection.measured_count`。

## Metadata 变更

```text
arch          → metadata.cpu
gpu_num       → metadata.gpu_count
replicas      → metadata.replica_count
backend       → metadata.engine
other_params  → metadata.engine_params
case_id       删除；由系统自动生成 run_id
```

`--disable-ignore-eos` 在新版用 `target.extra_body = { ignore_eos = false }` 表达。
