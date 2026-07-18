# Legacy Migration Decisions

这些项目不会伪装成等价兼容。legacy translator 会在能够识别的配置上提前失败，
并给出迁移方向。

| 旧能力 | 决定 | 迁移方式 |
|---|---|---|
| `dynamic_max_concurrency=inf` | retired | 设置有限 concurrency / max in-flight |
| inline synthetic 与 `shakespeare`/`random-*` | retired | 生成有界数据文件或 `synthetic-token` manifest |
| 自动探测 model/response mode | retired | 显式设置 `target.model` 和 `target.protocol` |
| per-user float `warmup_num` | retired as implicit slicing | 预切分用户 trace，或使用显式 first-turn warmup |
| 运行中动态替换 hook/policy | rejected | Run 启动前通过分类 mapping 冻结组件图 |
| file/MySQL 直接作为 compare 事实源 | retired from core | 先同步/导入 canonical SQLite，再按 run ID compare |
| 无界明细 HTML/Excel | retired | HTML 只含聚合，CSV/XLSX 使用批量/分卷导出 |

PyInstaller spec、Docker/Helm 和旧 `scripts/` 是交付或离线运维资产，不属于
benchmark runtime 的功能覆盖。它们尚未迁移，因此不能据此声称发行包完全替代
旧仓库；需要单独的 deployment/tooling 迁移项目和验收环境。
