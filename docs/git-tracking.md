# Git 文件边界

Git 保存源码、构建与运行配置、锁文件、测试、可复用 fixture、文档，以及经过筛选的精简结果摘要。按文件职责判断，不按扩展名批量删除：Grafana JSON、Exporter HTML 模板、环境变量示例、协议 crate 入口和设计资料都有独立用途。

以下内容保留在本地或制品存储，不纳入 Git：

- `benchmarks/reports/` 中的运行报告、逐请求数据、日志、覆盖率输出、诊断快照和证据包；目录说明文件除外。
- `repository/tokenizer/` 中下载的模型/tokenizer 资源，以及 `repository/datasets/` 中的外部语料；资源说明和校验清单保留在 Git。
- 虚拟环境、缓存、构建输出、运行数据库及 WAL/SHM、真实 `.env` 文件。`.env.example` 保留在 Git。

历史 Markdown 中指向 `benchmarks/reports/` 的链接是本地证据路径，只有拥有对应原始产物时才能访问；新克隆不会自带这些文件。Git 中保留文字结论、复现代码和 `docs/research/evidence/` 内的精简摘要或文件指纹。原始记录仍有复核价值，移出 Git 跟踪不等于删除本地文件。

模型资源是实际服务测试的前置条件，说明见 [本地资源](../repository/README.md)。现有 tokenizer 快照缺少可核验的来源 repo/revision；校验清单只固定当前本地文件身份，不代表已经确认上游版本。禁止把未知版本写成 `latest` 或编造固定 revision。

Docker 构建仍可复制构建上下文中已准备的本地 `repository/` 资源，也可在运行时只读挂载。Git 忽略与 Docker 构建输入属于不同边界；参见 [部署说明](../deploy/README.md)。

本次审查只清理当前 Git 跟踪范围，保留本地文件，不重写已有历史。已进入旧提交的大文件需要另行授权历史清理，才能从历史对象中移除。
