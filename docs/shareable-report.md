# 对外可分享结果报告（v1）

v1 是一份可以交给团队外的单 Run 骨架。它从已提交的 ResultReader 摘要派生，不另算指标公式。对内 console 与 HTML 报告保持原样。`perf-benchmark report` 仍然只生成对内 HTML。

## 路径

落地在独立 Exporter `shareable`（`perf_benchmark/plugins/exporter/shareable/`），而不是把内部 HTML 报告改成对外版。内部 HTML 会嵌入实验证据、分组和结果页；对外骨架只保留下面四节，避免把 debug 材料整包带出去。

A/B 比较版式延后。一次 Run 里的每个 Trial 重复同一套单 Run 小节，不计算跨 Trial 差值。报告正文会写明这一点。

## 配置

在 `pipeline.exporter.plugins` 里追加。Console 仍然先输出。

```yaml
exporter:
  plugins:
    - plugin: shareable
      settings:
        output: results/shareable-report
```

`output` 是目录，默认 `shareable-report`。相对配置文件所在目录解析，支持 `~`。目录里固定写 `report.md` 和 `report.html`。该目录、这两个文件，以及它们被当成 SQLite 主文件或 `-wal` / `-shm` 时，导出直接失败，不覆盖已有结果库。读取或渲染失败时，已有 `report.md` / `report.html` 保持不动。

可运行示例：[`examples/shareable/export.yaml`](../examples/shareable/export.yaml)。

Run 必须已经是 `succeeded`、`failed` 或 `cancelled`。进行中的 Run 不能生成这份终态骨架。

## 章节

模板标识是 `shareable-v1`。

| 节 | 内容 |
| --- | --- |
| Summary | 模型、端点类型、负载形态、测量窗口、一句结论。另有 Run 身份和状态。 |
| Core metrics | TTFT、ITL、请求吞吐（`workload_rps`）、输出吞吐（`workload_completion`）的 p50 / p90 / p95 / p99 或标量值；成功与失败计数。`goodput_rate` 或 `request_goodput` 有记录时才增加 goodput 行。 |
| Experiment conditions | 工具 git SHA、tokenizer 指纹、recipe / plugin id、并发、时长、warmup。 |
| SLO | 表头固定。阈值和状态单元格只有 `PENDING`。 |

测量窗口优先用 Trial 的 `overall`；没有这份窗口时用第一条已记录窗口。封面写实际采用的窗口名。多个 Trial 的窗口不一致时，封面写明按 Trial 分别采用，并且优先 `overall`。

结论只复述 Run 状态和已观测的成功/失败计数，并声明 SLO 阈值仍是 `PENDING`。计数没有完整观测时不把缺失写成 0。不可用指标保留 `unavailable` 和原因，不用 0 填充。

模型、端点类型和插件 id 来自 Run evidence 里已经记录的条件。端点类型是协议插件（以及 streaming / non-streaming），不是服务 URL。没有记录的条件写 `unknown`，不猜测。

并发取 `target_concurrency`，否则 `max_concurrency`，否则 `max_active_sessions`。时长取所选窗口的 `duration_s`。warmup 只读取条件、调度事实或准备元数据里名字含 `warmup` 的标量；没有则是 `unknown`。

## SLO

准确性可接受偏差和工具侧 SLO 数字仍是 TBD。v1 不填这些数字，也不把核心表里的实测值抄进 SLO 表。阈值列和状态列的每个单元格都是 `PENDING`。数字拍板后回填，不改这张表的结构。

## 脱敏默认

对外字段白名单仍是 TBD。在白名单确定之前，凡是写进 Markdown 或 HTML 的文本都经过下面的默认规则。免责声明是占位句，文案未定，不阻塞骨架。

| 规则 | 行为 |
| --- | --- |
| URL userinfo | `scheme://user:password@host` 和 `scheme://user@host` 去掉 userinfo，保留 scheme 和 host。 |
| 本地路径 | 换成 `[REDACTED_PATH]`。POSIX 前缀：`/home`、`/Users`、`/tmp`、`/private`、`/root`、`/var`、`/opt`、`/mnt`、`/workspace`、`/Volumes`。另含 `file://` URL 和 Windows 盘符路径（`C:\...`）。 |
| 明显密钥 | PEM 私钥、`Bearer` token、`sk-` 密钥（连字符后至少 8 位）、AWS access key id（`AKIA` + 16 位）、GitHub token（`ghp_` / `gho_` / `ghu_` / `ghs_` / `ghr_` / `github_pat_`）、Slack token（`xoxb-` 等 `xox` 前缀）。`api_key`、`access_token`、`secret`、`password`、`token`、`authorization` 的赋值换成 `[REDACTED]` 或 `[REDACTED_KEY]`。 |

裸十六进制 git SHA 和 tokenizer 指纹保留。这些规则是导出时的第二道过滤，不是字段选择。请求参数、错误字符串、comparison 轴、sweep 过程和数据库路径本来就不进入模板。

## 不包含

- 不替代 Observation 工作台，也不读取它的实时面。
- 不嵌入请求正文、Turn、Attempt、分组明细、结果页 JSON 或内部 debug dump。
- 不绑定生产 URL，不生成 PDF。
- 不发明 SLO 或准确性数字。

## Changelog

### v1 — 2026-10-27

- 新增 Exporter `shareable`，一次 Run 同时写出 Markdown 和 HTML。
- 封面、核心表、实验条件和 SLO 占位按上面的骨架固定。SLO 值单元格只写 `PENDING`。
- 默认脱敏覆盖 URL userinfo、本地路径和明显密钥。白名单与免责声明文案保持 TBD。
- A/B 比较版式延后；多 Trial 只重复单 Run 模板。
- 离线 fixture：`tests/exporter/fixtures/shareable_golden.json`。
