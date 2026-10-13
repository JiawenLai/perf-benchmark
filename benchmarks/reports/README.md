# 本地基准运行产物

此目录保存运行生成的报告、日志、请求记录和诊断证据，不提交 Git。原始产物按实验复核需要保留在本地或制品存储；经过筛选的长期结论放在 `docs/`，精简机器可读摘要放在 `docs/research/evidence/`。

历史文档中的原始文件链接需要对应本地产物。2026-10-13 清理前的 117 个历史文件身份保存在 [SHA256 清单](../../docs/research/evidence/historical-benchmark-artifacts-2026-10-13.sha256)，可从仓库根目录校验：

```bash
shasum -a 256 -c docs/research/evidence/historical-benchmark-artifacts-2026-10-13.sha256
```

该命令要求原始文件已在本地；它不下载或恢复文件。文件提交边界见 [Git 文件边界](../../docs/git-tracking.md)。
