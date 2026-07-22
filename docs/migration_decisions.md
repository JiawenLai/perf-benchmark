# Legacy Migration Decisions

这些项目不会伪装成等价兼容。legacy translator 会在能够识别的配置上提前失败，
并给出迁移方向。

| 旧能力 | 决定 | 迁移方式 |
|---|---|---|
| `dynamic_max_concurrency=inf` | retired | 设置有限 concurrency / max in-flight |
| inline synthetic 与 `shakespeare`/`random-*` | replaced by bounded manifest | legacy adapter 在 Run 前物化内容寻址的 `synthetic-token` manifest；reader 流式生成并使用有界磁盘资产 |
| 自动探测 model | retained with preflight | 数据集 prepare 前调用 `/v1/models`；未配置时选择首个 ID、记录多模型 warning，并将 resolved model 冻结进 effective config/manifest |
| 自动探测 response mode | retired | 显式设置 `target.protocol`；服务发现不得猜测 payload/decoder 协议 |
| per-user float `warmup_num` | retired as implicit slicing | 预切分用户 trace，或使用显式 first-turn warmup |
| 运行中动态替换 hook/policy | rejected | Run 启动前通过分类 mapping 冻结组件图 |
| file/MySQL 直接作为 compare 事实源 | replaced by bounded import | 离线 export 逐行/逐批导入临时 canonical SQLite，再按 run ID compare；不进入 benchmark 热路径 |
| 无界明细 HTML/Excel | retired | HTML 只含聚合，CSV/XLSX 使用批量/分卷导出 |

PyInstaller spec、Docker/Helm 和旧 `scripts/` 是交付或离线运维资产，不进入
benchmark runtime 热路径。它们已通过 package-native 发行资产和显式离线子命令迁移；
PyInstaller 冻结二进制已 smoke test；Docker image 已在 Colima 中完成 non-root、数据卷、
可选依赖和 CLI/schema smoke；Helm 已在隔离 k3d 集群完成 install/upgrade。真实部署发现
PVC 会遮蔽镜像内目录，chart 0.2.1 使用 non-root initContainer 创建输出和日志目录。
