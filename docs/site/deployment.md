# 本地与 Docker 部署

通过同一个 Perf 服务使用工作台、Docs 和任务入口。

## 源码安装

先按[快速开始](quickstart.md)安装依赖并构建前端。

## 本地工作台

```bash
bash scripts/start-workbench.sh
```

脚本使用 `results/` 和 `workbench-configs/`，默认监听本机 8088 端口。仅提供结果目录时，可以通过 `perf-benchmark results serve --root /absolute/results` 启动只读工作台。开启上传和启动任务需提供可用的 `--config-root`，结果根目录需可写。

从首页点 Docs 即可访问同一服务的 `/docs`。启动页读取服务端场景和挂载的数据目录。

## Docker 启动

源码构建先准备[共用首页 wheel](../benchmark-hub.md)。需要自定义挂载时，在 `deploy/.env` 设置以下宿主机绝对路径，再从仓库根目录启动。

```text
BENCHMARK_CONFIG=/absolute/configs
BENCHMARK_DATA=/absolute/datasets
BENCHMARK_TOKENIZER=/absolute/tokenizer
```

```bash
bash deploy/benchmark/deploy.sh up
```

标准部署包含工作台控制入口和内置场景。容器里的数据、tokenizer 和场景目录分别是 `/work/datasets`、`/work/tokenizer` 和 `/work/config`。从网页运行时，任务的数据库和报告在 `/work/results/runs/<任务ID>/`。

## 地址与选配诊断

- `/` 是 Perf 首页，`/docs` 是本地文档站，`/benchmarks` 是 Perf / Eval 入口。
- 模型地址需从实际执行压测的进程或容器可达。默认只在宿主机回环地址发布工作台。
- Observation 可按需启动，工作台可通过同源 `/grafana/` 访问已接入的诊断。

详见[安装与工作台配置](../workbench.md)和[Docker 部署步骤](../user-guide.md#7-完整-docker-部署)。
