# 旧版 dynamic 场景迁移

这里专门收录旧版命令和新版配置的对应关系。旧版命令作为可追溯参考保留；新版请优先用 TOML 校验后再运行。

| 场景 | 旧命令参考 | 当前 TOML | 当前启动方式 |
|---|---|---|---|
| OpenQA 问答 | `openqa-legacy-command.sh` | `openqa-question-answer.toml` | `openqa-matrix-current.sh` |
| SWE-bench AI Coding | `swe-bench-legacy-command.sh` | `swe-bench-ai-coding.toml` | 直接 `run --config` |

## OpenQA 问答场景

旧版是一条 `dynamic` 命令，同时把并发数和请求数作成矩阵传入。当前 `sweep` 可以一次重用数据测多个并发；如果要保留旧版 `1→10、2→20、4→40...` 的“每个并发对应不同 num-prompts”关系，使用 `openqa-matrix-current.sh`，它会对每个配对启动一次 Run。

```bash
chmod +x openqa-matrix-current.sh
./openqa-matrix-current.sh
```

## AI Coding / SWE-bench 场景

`--max-concurrency 40` 映射为 `workload.concurrency = 40`，`--max-duration 1200` 映射为 `workload.duration_s = 1200`，`--num-prompts 10000` 映射为 `sampling.count = 10000`。旧版 `--per-user-replay` 是旧调度器的用户回放开关，当前配置没有同名字段；示例保留数据原顺序，如果数据实际是多轮对话，应改用 `conversation-recipe + fixed-active-sessions` 或 `session-request-rate`。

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
