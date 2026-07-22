# Legacy CLI Coverage Matrix

审计基线为旧版 `benchmark/config/args_parser.py` 的 95 个长参数。该账本只说明 CLI 迁移状态；它不把旧部署脚本、报告视觉样式或外部工具算作 runtime 已覆盖。

状态定义：

- `implemented`：旧 flat CLI 可解析，并翻译到 typed config；别名归并到同一字段。
- `capability-gated`：只在蓝图允许的显式 recipe 中保留，否则给出迁移错误。
- `equivalent-no-op`：新版默认已关闭相应的自动后处理，保留旧 flag 不改变结果。
- `new-command`：能力由新版顶层或独立子命令提供。
- `retired`：不会静默近似；legacy adapter 返回可执行的迁移错误。

<!-- legacy-cli-matrix:start -->
| Status | Count | Old flags |
|---|---:|---|
| `implemented` | 78 | `--api`, `--api-key`, `--apikey`, `--base-url`, `--best-of`, `--burstiness`, `--common-prefix-num-tokens-distribution`, `--conversation-sampling`, `--cycle`, `--cycle-duration`, `--dataset`, `--dataset-path`, `--dataset-type`, `--disable-acc`, `--disable-ignore-eos`, `--disable-pbar`, `--disable-stream`, `--disable-thinking`, `--disable-wait-client-send-all`, `--disable-warm`, `--dynamic-fixed-output-len`, `--dynamic-max-concurrency`, `--enable-early-stop`, `--endpoint`, `--extra-body`, `--extra-headers`, `--goodput`, `--input-len`, `--logprobs`, `--max-active-conversations`, `--max-concurrency`, `--max-duration`, `--max-num-conversations`, `--max-tokens`, `--max-turns`, `--metadata`, `--model`, `--num-clients`, `--num-conversations`, `--num-prompts`, `--num-tokens-distribution`, `--num-turns-distribution`, `--output-len`, `--output-num-tokens-distribution`, `--parallel`, `--per-user-replay`, `--prefix-num-tokens-distribution`, `--request-rate`, `--response-mode`, `--result-dir`, `--result-filename`, `--seed`, `--shuffle`, `--skip-first-turn`, `--slo-logic`, `--stop-slo`, `--stop-strategy`, `--synthetic`, `--synthetic-base-dataset-path`, `--synthetic-base-dataset-type`, `--synthetic-input-len`, `--synthetic-max-image-resolution`, `--synthetic-mean`, `--synthetic-multi-turn`, `--synthetic-output-len`, `--synthetic-prefix-len`, `--synthetic-prefix-num`, `--synthetic-prompt-num`, `--synthetic-range-ratio`, `--synthetic-sample-dist`, `--synthetic-stddev`, `--text-files`, `--time-out`, `--tokenizer-path`, `--url`, `--use-time-replay`, `--warmup-num`, `--warmup-step` |
| `capability-gated` | 1 | `--enable-shared-prefix` |
| `equivalent-no-op` | 2 | `--disable-export-to-excel`, `--disable-push-to-mysql` |
| `new-command` | 6 | `--config`, `--help`, `--max-samples`, `--no-html`, `--output`, `--version` |
| `retired` | 8 | `--disable-save-result`, `--encoding`, `--export-col`, `--log-level`, `--print-stats`, `--profile`, `--sheet-name`, `--warmup-percentages` |
<!-- legacy-cli-matrix:end -->

## Migration Decisions

`--enable-shared-prefix` 只映射到 typed `loogle` conversation recipe。旧 inline synthetic 参数由 compatibility adapter 冻结到内容寻址的 bounded manifest；`--synthetic-sample-dist=custom` 逐条规范化 base dataset，以临时 SQLite 聚合长度并把有界 custom values 和内容寻址语料冻结到 manifest。

`--config` 仍兼容旧顶层入口；`--max-samples`、`--no-html` 和 `--output` 迁移到 `perf-benchmark stats`；`--help`、`--version` 由顶层 CLI 提供。

`--disable-export-to-excel` 仍由新报告流程替代。MySQL 推送现在由 `[output]` 下的
`push_remote` 独立控制：配置远端 sink（当前为 `[output.remote]`，落地实现为 MySQL）时默认本地 SQLite 与远端同时
保留/推送，`push_remote=false` 表示仅本地，`save_local=false` 表示远端成功后删除运行期 SQLite。

退役参数分为四组：

- Inline synthetic 参数由 adapter 物化为 `synthetic-token` manifest，以保持有界内存、版本和可复现性；custom base-dataset 分布使用外存聚合，最多冻结 512 个代表长度。
- `--disable-save-result` 与蓝图的 canonical local SQLite 冲突；事实库不可关闭。
- `--profile` 不再让 benchmark client 控制服务端 profiling；该操作属于独立运维流程。
- reader/export/stats 旧选项没有无损 typed mapping；应预转换输入，或使用 `stats`/`export` 子命令。per-user percentage warmup 应预切分 trace 或改用显式 first-turn warmup。

## Verification Rule

`tests/test_legacy_cli_matrix.py` 固定旧参数清单，验证每项恰好有一个分类，并确认当前 parser 仍能识别全部 flag。测试不 import 旧项目，也不复用旧单测。
