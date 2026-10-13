# 本地外部资源

`repository/` 是实际服务测试使用的本地资源位置。模型 tokenizer 和外部语料不纳入 Git，也不随 Python wheel 分发；Git 只保留说明和当前历史副本的 SHA256 清单。

当前本地 tokenizer 目录包括 `deepseek-v3`、`deepseek-v3-1`、`deepseek-v3-2`、`deepseek-v4`、`glm-5`、`qwen3-5`。这些目录的来源 repo 和 revision 尚未核实，目录名不能证明上游模型版本。恢复历史快照时，应使用已保存的本地资源副本并核对文件哈希；不能用未经核实的下载版本替代后声称输入一致。

按实际使用的模型准备所需目录，再将 Run 的 `normalization.settings.tokenizer_path` 或离线命令的模型路径指向该本地目录。普通测试自行生成小型 tokenizer fixture；真实数据与服务验收另有资源前置条件。

完整历史资源副本的校验方式，在仓库根目录执行：

```bash
shasum -a 256 -c repository/resources.sha256
```

只校验本地 `qwen3-5` 副本时：

```bash
rg 'repository/tokenizer/qwen3-5/' repository/resources.sha256 | shasum -a 256 -c -
```

校验命令不下载资源。清单记录的是当前本地文件身份，部分资源缺失时完整清单校验会失败；按需使用某个模型不要求准备其余模型。

外部语料说明见 [datasets](datasets/README.md)。Docker 可在构建时包含已准备的本地资源，或在运行时挂载；参见 [部署说明](../deploy/README.md)和 [Git 文件边界](../docs/git-tracking.md)。
