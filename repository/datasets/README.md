# 本地语料资源

此目录用于本地维护外部语料，正文不纳入 Git，也不随 Python wheel 打包。当前保留的历史副本为：

| 文件 | 来源记录 | 版本状态 |
| --- | --- | --- |
| `pg1184.txt` | Project Gutenberg PG 1184，The Count of Monte Cristo | 原始下载版本未核实 |
| `shakespeare.txt` | 旧 benchmark 的 Shakespeare 语料 | 获取来源和版本未核实 |

原件保留在本地，逐文件 SHA256 见 [资源清单](../resources.sha256)。哈希用于核对历史副本，不证明下载来源或上游 revision。它们是可选外部资源，普通测试不依赖这两份正文。

加载和离线生成按当前 [离线负载文档](../../docs/offline-workloads.md)配置实际数据路径与支持的格式。文件管理边界见 [本地资源说明](../README.md)和 [Git 文件边界](../../docs/git-tracking.md)。
