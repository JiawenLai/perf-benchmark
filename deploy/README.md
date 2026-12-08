# Docker 部署

第一次使用请先按 [部署、使用与操作手册](../docs/user-guide.md) 选择本地首跑或 Docker 路径。本文是 Docker 运维细节，不再承担新用户导航。

对内分发是两条，与[用户手册](../docs/user-guide.md#对内分发)一致。**Path A** 是仓库根目录的源码 + `uv sync --extra observation` / `uv run`。**Path B** 是使用 `bash deploy/deploy.sh` 本地构建并启动完整工作台，不推送镜像。不发布公共 PyPI 包或 deb；同批次离线 wheelhouse 的准备见[共用总首页打包](../docs/benchmark-hub.md)。镜像在构建时于容器内编译扩展。升级时仍走同一条路径并重跑：Path A 再执行 `uv sync --extra observation`；Path B 结束活跃测试后执行 `bash deploy/deploy.sh`，脚本不删除数据卷。Path A 构建失败时按手册检查 rustup 与 Rust 1.87.0。Path B 的宿主机不需要 Cargo；失败后重跑 `bash deploy/benchmark/deploy.sh build` 或 `up`。

Observation 与 perf-benchmark 分别部署：Observation 一个容器，Benchmark 工具、结果查询与网页压测和 Nginx 工作台入口各一个容器。浏览器从工作台同页切换“测试结果”和 “监控与排查”。GPU 服务器使用 Docker 或 nerdctl，可填写 SSH 配置自动远程部署，见 [GPU 部署](gpu/README.md)。

官方结果是 SQLite，入口是 `http://127.0.0.1:8088/#/runs`（ResultReader）。Grafana 与 `deploy/observation` 是可选排查，不是结果事实来源。首跑和 `deploy/benchmark` 不要求启动 Observation，也不改变 `observation.enabled` 的默认值 `false`。

浏览器打开 `http://127.0.0.1:8088/` 会进入 `#/dashboard` Cobalt 平台概览。首页是功能菜单、Stage 流水线和背景，没有合成性能图。Stage 示意图是流程说明：不发送请求，不创建 Run，不是吞吐、TTFT、TPOT、goodput 或 SLO 的实测。首页文案在 `frontend/src/platform/homepage.config.json`，不在本目录。

## 一键构建并启动

先准备[锁定的 benchmark-hub wheel](../docs/benchmark-hub.md)。默认入口一起启动工作台、采集服务和 Grafana。首次部署若未指定 `GRAFANA_ADMIN_PASSWORD`，脚本生成随机密码，保存在仅部署用户可读写的 `deploy/.env.grafana-password`，后续启动复用它。也可通过环境变量或 `deploy/.env` 设置初始密码，环境变量优先。显式空值和示例密码会在启动前报错。已有 Grafana 数据卷沿用其中的登录凭据。

```bash
bash deploy/deploy.sh
```

脚本从仓库 Dockerfile 构建 Benchmark 和 Observation，等待容器健康后返回。打开 `http://127.0.0.1:8088/#/control` 运行内置场景，在「资源诊断」点击「打开完整 Grafana 看板」可查看该 Run 及所选 Trial。两个页面共享 `8088` 端口，采集器和各观测后端使用 Docker 内网。

部署到带 HBM 的昇腾环境时，在节点配置中开启 `hbm`，并在 `deploy/.env` 设置 `OBSERVATION_ASCEND_HBM_URLS`。部署会验收每张卡的 HBM 指标，缺测时返回失败。[昇腾 HBM 部署验收](observation/README.md#昇腾-hbm-部署验收)

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `--port` | `8088` | 本机页面端口 |
| `--grafana` | `on` | `off` 关闭 Grafana，工作台继续提供原生资源诊断 |
| `--trace-mode` | `benchmark` | `benchmark` 关闭请求 Trace，`observe` 采集请求 Trace，`debug` 开启详细诊断 |
| `--trace-sample-rate` | `0.01` | 新建工作台任务的抽样比例，`1` 表示全量 |

使用反向代理时，在 `deploy/.env` 设置 `WORKBENCH_PUBLIC_URL` 为浏览器访问的公开地址。`--port` 控制本地监听端口。Trace 参数用于工作台创建的新任务。自定义场景中的 `trace_mode` 可以覆盖部署默认模式，直接运行 CLI 时由 Run YAML 配置。配置、数据集和 Tokenizer 路径可在 `deploy/.env` 中指定，压测结果和观测数据保存在 Docker 数据卷中。已有测试完成后，可用同一条命令更新部署并复用数据卷。

## 分别部署组件

| 组件 | 入口 | 容器 | 生命周期 |
| --- | --- | --- | --- |
| Observation | `bash deploy/observation/deploy.sh up`（minimal），日志和 Profile 用 `up full` | `perf-observation` | 按需常驻。minimal 四个进程，full 六个进程，共用同一个数据卷 |
| 结果查询 | 同 Benchmark 入口 | `results` 服务 | 常驻。通过 ResultReader 查询结果，在网页启动压测 |
| 工作台入口 | 同 Benchmark 入口 | `workbench` 服务 | Nginx 同源代理，默认 `127.0.0.1:8088` |
| Benchmark | `bash deploy/benchmark/deploy.sh up` | `perf-benchmark` | 常驻工具箱，进入后手动执行测试 |

两个入口支持 `build`、`status`、`stop`；Observation 另有 `logs`。`up` 会构建镜像并启动容器，**不会自动发压**。
脚本不删除数据卷，不推送镜像。更新配置/镜像前先结束活跃测试。

## 一次性配置与启动

前置：先准备 `.build/benchmark-hub/` 的固定版本共享 wheel 与 manifest（见[共用总首页打包](../docs/benchmark-hub.md)），再使用 Docker Engine、Compose v2；拿到构建输入后，宿主机不需要 Python、uv、Rust 或 Node。首次构建需要访问镜像仓库、PyPI、Cargo 和 npm registry。

```bash
cp deploy/.env.example deploy/.env
# 编辑可选的绝对数据集/tokenizer/config 目录。只看官方结果时可以先不改 Grafana 密码。
bash deploy/benchmark/deploy.sh up

docker exec -it perf-benchmark bash
```

打开 `http://127.0.0.1:8088/` 先进入平台概览。官方结果在 `http://127.0.0.1:8088/#/runs`。这条路径不启动 Observation。

需要排查时可启动诊断容器。默认 **minimal** 运行 Grafana、Prometheus、Tempo 和 Alloy。日志和 Profile 使用 **full**，另发布 3100、4040、9999。

```bash
# 先通过环境变量或 deploy/.env 设置 GRAFANA_ADMIN_PASSWORD，使用随机长密码
bash deploy/observation/deploy.sh up
# bash deploy/observation/deploy.sh up full
```

只用工作台的 Run 资源诊断时，可运行 `bash deploy/observation/deploy.sh up direct`，只启动 Prometheus，复用同一份目标注册和数据卷。详细行为见[观测平台运维](observation/README.md)。

两个脚本读取 `deploy/.env`。Grafana 管理员密码优先使用环境变量，其余同名配置以文件为准。`DEPLOY_ENV_FILE` 可指定另一份可信环境文件。Observation 裸 `up` 固定为 minimal，其他档位由命令参数选择。
minimal 或 full 启动后，在工作台切换到 “监控与排查”，首次使用时在页面内按已有 Grafana 账号登录。minimal 下 `/grafana/` 可以打开；缺 Loki 或 Pyroscope 的面板显示缺失，不填零。
`WORKBENCH_PORT` 指定宿主机 loopback 端口；`WORKBENCH_PUBLIC_URL` 是浏览器实际访问的 HTTP(S) origin，默认 `http://127.0.0.1:8088`。换端口时同步修改公开 URL。远程访问使用 SSH 隧道，或反向代理到宿主机 `127.0.0.1:8088`；HTTPS 代理须保留 `/` 和 `/grafana/` 路径及 Host、Origin、WebSocket Upgrade，并传递 `X-Forwarded-Proto`。标准网关仅支持站点根路径，拒绝 `/bench` 等 URL 前缀。详见[工作台说明](../docs/workbench.md)。

打开工作台的 `/benchmarks` 可以选择 Perf 或 Eval。Compose 通过共享的 `OBSERVATION_NETWORK` 探测 Eval，`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`。`EVAL_BENCHMARK_PUBLIC_URL` 是浏览器跳转地址，默认为 `http://127.0.0.1:5001/`。通过反向代理访问或修改 Eval 宿主机端口时，设置实际公开地址。本机安装依赖并构建工作台后，可运行 `scripts/start-workbench.sh`，默认通过 `http://127.0.0.1:5001/` 连接 Eval。

密码不会写入镜像或提交 Git。Rust 扩展在镜像构建阶段编译；运行镜像只包含 Python 环境和已安装扩展，不包含 Cargo。
`deploy/benchmark/deploy.sh` 用 `uname -m` 选择 `linux/arm64` 或 `linux/amd64`，并覆盖本次命令的 `DOCKER_DEFAULT_PLATFORM`。Compose 文件里的 `platform` 使用同一个值。不需要 `docker buildx` 才能做这次单架构构建。若 Compose 提示 Bake 需要 buildx，它会退回默认构建器，构建仍继续。linux/arm64 使用 Rust 的 `target-cpu=generic`，不传 `target-cpu=native`。构建最后检查 `perf_benchmark._native` 是当前容器的 ELF，再导入 Paramiko、SciPy 和 Pillow。
Apple Silicon 的 Linux 虚拟机有时会宣告 SVE/SVE2，但执行 `cntb` 会收到 SIGILL。镜像里的 `sve-probe` 只在 aarch64 且 HWCAP 带有 SVE 或 SVE2 时执行这条指令；指令故障才设置 `OPENSSL_armcap=0`，让 Paramiko 依赖的 OpenSSL 跳过 ARM 分派。没有这些能力位、探测成功，或架构不是 aarch64 时不设置该变量。这不改变请求计时。
镜像安装锁文件中的项目、Observation、生产 Trace 和 GPU 远程部署依赖，安装 release 扩展；运行测试时不编译或下载 Rust 依赖。
BuildKit 会在构建机缓存已下载的第三方依赖，网络中断后可重新执行同一条部署命令。工作台和原生扩展随当前源码重新打包。
构建阶段安装 Git，用于读取锁文件中固定 revision 的 datasets 依赖；Git 不进入运行镜像。首次构建需要访问 GitHub、PyPI 和 crates.io。系统代理已开启不代表构建进程已使用代理；需要代理时，为 `docker build` 传入 `--build-arg HTTP_PROXY=... --build-arg HTTPS_PROXY=...`，地址须能从容器访问。
示例位于 `/opt/perf-benchmark/examples`，构建上下文中的本地 `repository/` 会复制到
`/opt/perf-benchmark/repository`；GPU 远程部署脚本位于 `/opt/perf-benchmark/deploy/gpu`。
Git 不分发模型 tokenizer 和外部语料，首次 clone 后须自行准备。可在构建前放入本地
`repository/`，随镜像复制；也可通过 `deploy/.env` 的 `BENCHMARK_TOKENIZER` 指定宿主机
tokenizer 目录，运行时只读挂载到 `/work/tokenizer`，并在 Run YAML 使用对应容器路径。
资源准备与[历史副本校验清单](../repository/resources.sha256)见[资源说明](../repository/README.md)。
历史快照的来源与 revision 尚未核实，校验清单只确认副本一致；用于正式测量的 tokenizer
须与被测模型匹配。
镜像包含部署脚本和配置模板。运行时挂载私有远程配置、正式数据集以及匹配模型的 tokenizer。

首次启动 Benchmark 时，脚本创建默认挂载目录，并把 [run.yaml](benchmark/run.yaml) 复制为
`deploy/benchmark/config/run.yaml`；已有配置不会覆盖。数据集和 tokenizer 须由你准备，空目录不代表测试已具备条件。

## SSH 部署 DCGM

此入口可在宿主机运行（需要 Python 3.11+ 与 uv），也可使用 Benchmark 镜像内的脚本和 Paramiko。配置中填写 SSH IP、端口、用户名、密码，以及与 GPU 驱动兼容的 DCGM Exporter 镜像。

```bash
cp deploy/gpu/remote.example.yaml deploy/gpu/remote.local.yaml
chmod 600 deploy/gpu/remote.local.yaml
# 编辑配置后运行
uv run --group gpu-deploy python deploy/gpu/remote.py deploy/gpu/remote.local.yaml
```

在容器内运行时，将私有 YAML 放入 `/work/config/` 后执行以下命令。

```bash
python /opt/perf-benchmark/deploy/gpu/remote.py /work/config/remote.yaml
```

首次连接请核实主机指纹。权限、镜像前置条件和指标验证见 [GPU 部署](gpu/README.md)。

## 容器内执行测试

进入容器后，使用正常的 CLI 命令：

```bash
perf-benchmark --help
# 先在 /work/config/run.yaml 中填写实际推理地址、模型、数据和新的 saver.path
perf-benchmark run /work/config/run.yaml 2>/work/logs/run-001.log
```

镜像内支持 `run`、`tui`、`experiment`、`compare`、`report`、`observe`、`results`、`dataset` 全部 CLI 入口。
不连接外部模型、并让工作台看到这次 Run：

```bash
bash deploy/benchmark/deploy.sh smoke
```

它在工具箱中执行 LongBench mock smoke，把 SQLite 写到 `/work/results`，并检查 `http://127.0.0.1:8088/api/runs` 含有该 Run。只在容器里查看命令、不更新工作台时：

```bash
python /opt/perf-benchmark/examples/scenarios/run.py 02-sweep-single-longbench --smoke
```

这条默认写到镜像内的 `examples/scenarios/debug/`，`#/runs` 不会列出它。

也可只构建工具镜像，用已有模型与服务运行，不启动本仓库的 Observation 平台：

```bash
docker build --platform linux/arm64 -f deploy/benchmark/Dockerfile -t perf-benchmark:local .
docker run --platform linux/arm64 --rm -it -v perf-benchmark-work:/work perf-benchmark:local perf-benchmark --help
```

x86_64 宿主机把上面的 `linux/arm64` 换成 `linux/amd64`。更直接的做法是 `bash deploy/benchmark/deploy.sh build`，由脚本选择平台。

示例读取 `/work/datasets/requests.jsonl` 和 `/work/tokenizer/`，结果写到 `/work/results/run-001.db`。
`openai-messages` 数据行须包含 `id`、`token_name`、`created`、`messages`；tokenizer 目录须完整且可由 AutoTokenizer 加载。
每次测试使用新的 SQLite 路径和日志名。可在宿主机编辑 `deploy/benchmark/config/` 中的 YAML，容器立即可见。
从另一个终端 `docker exec -it perf-benchmark bash` 可再次进入同一工具容器；并发 Run 仍须独立结果路径。

推理 API 和 `/metrics` 地址应从容器内可达；远端 GPU 服务不能填写 localhost。
Run YAML 不展开 `${VAR}`。需要 API Key 时设置
`pipeline.executor.settings.api_keys: [{env: PERF_TARGET_API_KEY}]`，通过部署进程环境将该变量传入工具容器。
网关多 Key 使用 `api_keys: [{env: GATEWAY_API_KEY_A}, {env: GATEWAY_API_KEY_B}]`，
`api_key_sampling: uniform` 等概率采样；改为 `weighted` 后可在各条目填写 `weight`。
每个实际 Attempt（含 retry）独立抽取，预热使用相同分布；配置的环境变量缺失或为空会启动失败。
无鉴权时使用默认 `api_keys: []`。不把凭据写入 YAML、标签、SQLite 或日志。

取消测试使用该测试终端的 Ctrl-C，等待收尾完成。退出 shell 不会停止工具容器；重启工具容器不会恢复被中断的 Run。
**结束所有测试后再 `stop`，停止容器不能代替正常的 Run 取消与 drain。**

## Docker 网页起 Run

运行 `bash deploy/benchmark/deploy.sh up`，打开 `http://127.0.0.1:8088/#/control`。选一个内置场景，填写服务地址、模型、数据集路径及场景显示的负载参数，API Key 可留空。点击「启动测试」即可发压。13 个模板由镜像提供。已有自定义配置也可以从列表选择。

将正式数据放入 `BENCHMARK_DATA`，将模型分词器放入 `BENCHMARK_TOKENIZER`。两者在容器内分别为 `/work/datasets` 和 `/work/tokenizer`。工作台通过独立子进程执行每次测试，结果写入 `/work/results/runs/<任务ID>/results.sqlite`。访问入口默认绑定回环地址。详见[网页操作步骤](../docs/workbench.md#docker-网页起-run)。

## 持久化与文件位置

| 内容 | 容器路径 | 保存位置 |
| --- | --- | --- |
| Observation 后端数据 | `/data/<服务名>/` | 一个 Docker named volume。minimal 与 full 共用；未启动的 Loki/Pyroscope 目录仍保留，进程不跑 |
| Benchmark 结果、缓存 | `/work/results/`、`/work/cache/` | Benchmark 的独立 named volume |
| 测试配置 | `/work/config/` | `BENCHMARK_CONFIG`；默认 `deploy/benchmark/config/` |
| 数据集 | `/work/datasets/`，工作台可管理 | `BENCHMARK_DATA`，默认 `deploy/datasets/` |
| tokenizer | `/work/tokenizer/`，工作台可管理 | `BENCHMARK_TOKENIZER`，默认 `deploy/tokenizer/` |
| Benchmark 文件日志 | `/work/logs/` | `deploy/observation/logs/`，Observation 只读挂载 |
| Observer 发现文件 | `/work/targets/` | `deploy/observation/targets/`，Observation 只读挂载 |

工作台服务可写入数据集和 tokenizer 的宿主机目录。命令行工具容器保持这两个挂载只读。

正式 SQLite 放在 Docker 引擎的本地数据卷中，避免 Colima 的宿主目录共享或 NFS/SMB 成为 SQLite/WAL 写入介质。
默认 Benchmark 使用部署用户的 UID/GID，便于写入宿主配置与日志目录。数据卷内只存该组件自己的数据。
不要将 Docker data-root 放在网络文件系统。删除容器不会删除 named volume；脚本不执行 `down -v`。

测试完全结束、writer 关闭后再复制结果：

```bash
mkdir -p deploy/results/run-001
# 复制整个结果目录，包含可能存在的 WAL 文件；不要复制运行中的数据库
docker cp perf-benchmark:/work/results/. deploy/results/run-001/
```

容器停止后仍可 `docker cp`，也可将保留的卷挂载到专用读取容器。备份、清理和保留期限由使用者管理。

## Observation 网络与运维

四个容器使用同一 Docker 网络 `perf-observation`。平台内部通过 loopback 互联，
容器之间通过 `observation` / `perf-benchmark` DNS 名通信。此默认组合部署在同一 Docker 主机上。
Observer 监听容器内 `0.0.0.0` 的动态端口，并公布 `perf-benchmark:<port>`；不将这些动态端口发布给宿主机。
每个 Observer 使用独立发现文件，退出时撤销自己的注册，平台 Alloy 可以同时发现多个 Run。

统一工作台根地址是 `http://127.0.0.1:8088/`，默认 `#/dashboard`。官方结果入口是 `http://127.0.0.1:8088/#/runs`。Nginx 将 `/` 转给 `results:8088`，将 `/grafana/` 原样转给 `observation:3000`。Grafana 11.6.11 与 Infinity 4.0.0 固定在镜像中。Grafana 使用公开 origin 下的 `/grafana/`，通过登录认证访问。工作台在新标签页打开 Grafana。网关支持 Grafana Live WebSocket。固定看板中的 Run、请求和 Trace 链接在 iframe 内打开。公开列表是 `/grafana/d/perf-runs`，单 Run 看板是 `/grafana/d/perf-run`。
结果查询服务只对 Docker 网络暴露。网页启动的 Run 由 `results` 写入共享结果卷。Benchmark 与 results 共享 `result-coordination` 卷管理租约及清理互斥；协调文件不是正式结果。Grafana 3000 仅为 Docker 网络内部端口，未发布到宿主机；管理员也从工作台公开 `/grafana/` 入口登录。其他 Observation 端口默认 `OBSERVATION_BIND_IP=0.0.0.0`，可指定宿主机内网地址。

| 入口 | 宿主机端口 | 档位 |
| --- | --- | --- |
| 工作台与 Grafana | `127.0.0.1:8088`，可由 `WORKBENCH_PORT` 修改 | 工作台始终；`/grafana/` 需 Observation 已启动 |
| Alloy 状态 | 12345 | minimal 与 full |
| OTLP gRPC / HTTP | 4317 / 4318 | minimal 与 full |
| Prometheus / Tempo | 9090 / 3200 | minimal 与 full |
| Loki | 3100 | 仅 full |
| Pyroscope | 4040 | 仅 full |
| Profile SDK | 9999 | 仅 full |

平台应放在受控网络，只向需要的客户端开放入口。Tempo 的 OTLP 和各服务内部 RPC 端口不发布。minimal 不向宿主机发布 3100、4040、9999。
Docker 使用 [Supervisor](https://supervisord.org/configuration.html) 管理非 root 服务进程。minimal 启动 Grafana、Prometheus、Tempo、Alloy；`up full` 再启动 Loki 与 Pyroscope。
healthcheck 与 `up --wait` 只检查当前档位已经启动的进程。某个已启动的服务退出会重启，持续失败显示 unhealthy，部署命令不会报告成功。
停止时先关闭 Alloy 再关闭后端，容器有 180 秒清理时间。

```bash
bash deploy/observation/deploy.sh status
bash deploy/observation/deploy.sh logs
docker exec perf-observation supervisorctl status
# 所有测试结束后
bash deploy/benchmark/deploy.sh stop
bash deploy/observation/deploy.sh stop
```

Grafana 的管理员初始密码仅在新数据目录生效，已有数据卷通过 Grafana 管理功能改密。
Run 列表及总览、请求、客户端、服务与 GPU、诊断页面见 [Run 统一观测](../docs/run-observation.md)。日志与 Trace 关联见 [Observation 运维](observation/README.md)。
Observation 的数据和资源开销独立于 Benchmark 正式事实；部署在同一主机仍需评估 CPU、内存与 I/O 竞争。
服务端父子 Span 需要推理引擎埋点。
`config.alloy` 与 `config.minimal.alloy` 的推理引擎 scrape 使用 `metric_name_validation_scheme = "utf8"` 和 `metric_name_escaping_scheme = "allow-utf-8"`，保留服务原生的 `sglang:`、`vllm:` 名称，查询用原名。`up=1` 只说明抓到了目标。这些样本不是客户端 TTFT、ITL 或 SQLite 分位数。

## 推理服务的 Qwen3.5 tokenizer

历史 SGLang 0.5.20（Transformers 5.12.1）和 vLLM 0.29.0（Transformers 5.16.1）重建 `Qwen2Tokenizer` 时丢掉 `\p{M}`。新的服务进程在启动前安装 [qwen35-tokenizer.requirements.txt](serving/qwen35-tokenizer.requirements.txt)，精确版本是 Transformers 5.19.0。说明、三个历史计数来源和撤回方式见 [服务 tokenizer 正则](../docs/serving-tokenizer-regex.md)。已有 Run 里的服务 usage 不回写。

## 验证

```bash
uv lock --check
uv run pytest
# 本机 Docker 平台已就绪，且 Observation 以 full 启动时，额外验证真实后端的数据路径（使用明确的 fixture 负载）
bash deploy/observation/deploy.sh up full
PERF_BENCHMARK_OBSERVATION_STACK=1 uv run pytest tests/observation/test_stack.py tests/observation/test_e2e.py
```

配置测试不能证明真实 GPU 能力；GPU 镜像、驱动、CUDA 报告和正式性能仍需在目标服务器验证。
