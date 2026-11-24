# 快速开始

先用本地模拟服务验证安装，再连接实际推理服务。

## 安装与构建

源码运行需要 macOS 或 Linux、Python 3.11+、uv 和仓库固定的 Rust 工具链。构建 Web 资源还需要 Node.js。依赖安装前先按[共用首页打包说明](../benchmark-hub.md)准备 wheel。

```bash
uv sync --extra observation
(cd frontend && npm ci --omit=peer && npm run build)
```

安装细节见[使用手册](../user-guide.md#21-前置条件)。

## 本地模拟首跑

```bash
bash scripts/smoke-first-run.sh
```

脚本自动启动模拟服务，使用仓库内的 LongBench 样本和测试 tokenizer 完成并发扫描。看到最后一行的 `status: succeeded` 表示链路跑通。模拟结果保存在 `examples/scenarios/debug/`。

## 连接推理服务

1. 从仓库根目录运行 `bash scripts/start-workbench.sh`，打开 [启动测试](/#/control)。
2. 选一个内置场景，也可以从[兼容数据集](/docs?page=datasets)导入场景。
3. 填写服务基地址、模型 ID 和服务端可读的数据路径。需要鉴权时填写 API Key。

命令行运行可从 `examples/quickstart-openai.yaml` 开始。先换成实际的数据文件、tokenizer、地址和模型，再执行以下命令。

```bash
uv run perf-benchmark run examples/quickstart-openai.yaml
```

[quickstart-openai.yaml](../../examples/quickstart-openai.yaml "预览 YAML")

## 查看任务与结果

网页提交后用任务 ID 打开任务详情。独立 CLI 结果如果保存在工作台结果根目录内，可在[任务中心](/#/runs)查看。比较性能前先核对成功率、实际负载和使用的统计窗口。
