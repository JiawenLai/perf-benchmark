# 07 — 统一离线命令的机器可读输出

**What to build:** 让 automation 能直接消费 `stats`、`export` 和 `sync` 的 stdout，而无需过滤进度、Logo、日志或诊断文本。

**Blocked by:** 04 — 统一 Dataset Statistics 配置语义; 06 — 隔离 MySQL Runtime Secrets

**Status:** resolved

- [x] `stats` 成功时 stdout 只包含一个有效 JSON statistics document。
- [x] `stats --output` 生成 HTML artifact 时，JSON statistics 仍保持稳定。
- [x] `export` 成功时输出一个 JSON artifact summary，包含每个 artifact 的 format、path 和 SHA-256。
- [x] 多格式 export 在同一 JSON document 中报告全部 artifacts。
- [x] `sync` 输出 attempted、delivered 和 failed 的稳定 JSON 统计。
- [x] 正常日志、进度和诊断不写入这些命令的 stdout，错误统一留给 stderr。

## Answer

`stats`、`export` 和 `sync` 现各自输出单个稳定 JSON document，artifact 摘要包含 SHA-256。
