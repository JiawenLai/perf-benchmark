# perf-benchmark

```text
,-.----.                                                                          ,--.                   ,--,
\    /  \      ,---,.,-.----.       ,---,.              ,---,.     ,---,.       ,--.'|  ,----..        ,--.'|
|   :    \   ,'  .' |\    /  \    ,'  .' |            ,'  .'  \  ,'  .' |   ,--,:  : | /   /   \    ,--,  | :
|   |  .\ :,---.'   |;   :    \ ,---.'   |    ,---,.,---.' .' |,---.'   |,`--.'`|  ' :|   :     :,---.'|  : '
.   :  |: ||   |   .'|   | .\ : |   |   .'  ,'  .' ||   |  |: ||   |   .'|   :  :  | |.   |  ;. /|   | : _' |
|   |   \ ::   :  |-,.   : |: | :   :  :  ,---.'   ,:   :  :  /:   :  |-,:   |   \ | :.   ; /--` :   : |.'  |
|   : .   /:   |  ;/||   |  \ : :   |  |-,|   |    |:   |    ; :   |  ;/||   : '  '; |;   | ;    |   ' '  ; :
;   | |`-' |   :   .'|   : .  / |   :  ;/|:   :  .' |   :     \|   :   .''   ' ;.    ;|   : |    '   |  .'. |
|   | ;    |   |  |-,;   | |  \ |   |   .':   |.'   |   |   . ||   |  |-,|   | | \   |.   | '___ |   | :  | '
:   ' |    '   :  ;/||   | ;\  \'   :  '  `---'     '   :  '; |'   :  ;/|'   : |  ; .''   ; : .'|'   : |  : ;
:   : :    |   |    \:   ' | \.'|   |  |            |   |  | ; |   |    \|   | '`--'  '   | '/  :|   | '  ,/
|   | :    |   :   .':   : :-'  |   :  \            |   :   /  |   :   .''   : |      |   :    / ;   : ;--'
`---'.|    |   | ,'  |   |.'    |   | ,'            |   | ,'   |   | ,'  ;   |.'       \   \ .'  |   ,/
  `---`    `----'    `---'      `----'              `----'     `----'    '---'          `---`    '---'
```

面向大模型和 AI 网关的高性能负载测试引擎。`perf-benchmark` 用低客户端资源模拟真实用户场景，支持超长 prompt、千级并发、流式响应和准确的端到端性能统计；数据集准备、采样、请求调度、协议适配、指标计算和结果存储组织成一条有界内存流水线。

## 你可以用它做什么

- **高性能打流**：面向 1M token 级 prompt 和千级以上并发设计，持续校验 client CPU、内存、连接池和 event-loop 不成为瓶颈。
- **真实用户场景**：固定并发、固定/随机到达率、历史回放、多轮会话、上下文增长和用户 think time。
- **可复现实验**：固定配置、随机种子、数据快照、采样策略和运行事件，作为性能分析和回归比较能力，而不是产品唯一目标。
- **有界内存**：JSONL、CSV、Parquet、Arrow、XLSX、目录和 HuggingFace 数据逐条/分批读取，Prepared Dataset 和 Selection 使用冻结的有界快照。
- **多种负载模型**：固定并发、固定/随机到达率、历史回放，以及 sweep、warmup 和质量门禁。
- **协议与数据解耦**：OpenAI chat/completions/embeddings/rerank/audio，以及 MindIE、KTS、Mistral 变体；Profile 与协议 capability 独立组合。
- **完整结果事实**：请求、会话、trial、事件、流式指标、专用 Run Facts 和诊断写入 SQLite，可重新导出 HTML、CSV 或 XLSX，也可同步 MySQL。
- **可交付部署**：提供 `linux/amd64` 和 `linux/arm64` Docker 镜像及 Helm chart，镜像内置 tokenizer 和项目资源。

## 基本架构

```mermaid
flowchart LR
    A[数据集源] --> B[Native Loader]
    B --> C[Preparation Route + Profile]
    C --> D[Prepared Dataset]
    D --> E[Selection + Trial Allocation]
    E --> F[Bounded Workload Feed]
    F --> G[Protocol Client]
    G --> H[LLM 推理服务]
    F --> I[请求与运行事件]
    H --> I
    I --> J[结果 SQLite]
    I --> K[可选 MySQL Sink]
```

一次 `run` 的边界是：先严格校验配置和模型，再准备或复用冻结的数据快照，按 selection 构造
immutable Trial input，并让五种公开 Trial mode 统一通过 `LoadEngine.run_trial(...)` 执行，最后把原始结果
事实落到 SQLite。运行期间不会因为源数据集变大而把全量数据读进内存，也不会临时改变 scheduling
policy 或 prepared 数据。

## 快速开始：用 OpenQA 数据集压一次 OpenAI 兼容服务

下面的示例假设目标服务提供 `/v1/chat/completions`。实际 OpenQA JSONL 的每行包含 `question`、`human_answers` 和 `chatgpt_answers`：adapter 把 `question` 作为用户输入，优先取 `chatgpt_answers[0]`，没有时回退到 `human_answers[0]` 作为参考回答。

### 1. 安装

要求 Python 3.10+，推荐使用 [uv](https://docs.astral.sh/uv/)：

```bash
uv sync
```

### 2. 准备 OpenQA JSONL

从 OpenQA 数据集中抽取的一条记录如下；为了让快速开始保持简短，这里省略了同一记录较长的 `chatgpt_answers`：

```jsonl
{"question":"神州行手机号码成为空号了怎么办，卡里还有几十圆钱，还可以再用吗 ","human_answers":["如果停机时间不长，可以到移动公司营业厅办理余额转移的。"]}
```

把完整数据集放到配置文件旁边并命名为 `open_qa.jsonl`。例如：

```bash
cp /path/to/open_qa.jsonl ./open_qa.jsonl
wc -l ./open_qa.jsonl
```

示例使用本地 JSONL 文件，不会把数据集复制进内存或改写源文件。

### 3. 创建配置

保存为 `openqa-definition.yaml`，把协议 Activation 中的 `base_url` 和 `model` 改成实际服务值：

```yaml
benchmark:
  fact_store:
    database: results/openqa.db
activations:
  - name: openqa-corpus
    plugin: builtin/jsonl-dataset
    config:
      path: open_qa.jsonl
      work_dir: work/openqa
      profile: openqa
  - name: openqa-selection
    plugin: builtin/selection
  - name: openqa-load
    plugin: builtin/fixed-concurrency
    config:
      concurrency: 2
      measured_candidates_count: 10
      # cancel 可省略；配置后按 chunk、time 或两者触发请求级取消
      cancel:
        time:
          distribution: constant
          value: 2s
      retry:
        max_retries: 1
        reasons: [policy_cancelled]
  - name: openqa-api
    plugin: builtin/openai-chat
    config:
      base_url: http://127.0.0.1:8000
      model: your-model
      endpoint: /v1/chat/completions
      stream: true
      timeout_s: 600
```

`path`、`work_dir` 和 `database` 相对配置文件目录解析。这个 smoke test 默认先用
1 条数据预热，再用 10 条不重叠数据正式测试，所以 Selection candidate limit 为 11。正式扫压
可增加 Trial concurrency points 和对应的 candidate demand。

### 4. 校验、运行和导出

```bash
uv run perf-benchmark run --config openqa-case.yaml
```

运行结束后，控制台会显示 `run_id` 和 trial 摘要；保留该 ID 以导出报告：

```bash
uv run perf-benchmark export --db results/openqa.db \
  --run-id RUN_ID --format html --output results/openqa.html
```

也可以先检查数据分布，不触发目标服务请求：

```bash
uv run perf-benchmark stats --config openqa-case.yaml \
  --output results/openqa-stats.html
```

## Docker 部署

镜像的 entrypoint 已经是 `perf-benchmark`，因此容器命令直接写 `run` 或 `export`。下面示例使用本地构建镜像、宿主机网络和挂载目录；`/work` 放配置和数据，`/data` 保存 prepared 工作目录、日志和结果。

### 构建并运行

```bash
docker build -t perf-benchmark:0.4.0 .
mkdir -p docker-data
chmod ugo+rwx docker-data

docker run --rm -it \
  --add-host host.docker.internal:host-gateway \
  -v "$PWD:/work:ro" \
  -v "$PWD/docker-data:/data" \
  perf-benchmark:0.4.0 \
  run --config /work/openqa-definition.yaml \
  --set activations.2.config.base_url=http://host.docker.internal:8000 \
  --set activations.0.config.work_dir=/data/work/openqa \
  --set benchmark.fact_store.database=/data/results/openqa.db
```

命令通过 `--set` 把可写路径放到 `/data`，并让容器通过 `host.docker.internal` 访问宿主机的 8000 端口。目标服务不在宿主机时，删除 `--add-host`，接入服务所在的 Docker network，并把协议 Activation 的 `base_url` 改成容器可访问的地址。也可以直接准备容器专用 Definition，将数据集 Activation 的 `path`、`work_dir` 和 `benchmark.fact_store.database` 分别写成 `/work/open_qa.jsonl`、`/data/work/openqa` 和 `/data/results/openqa.db`。

## Helm 部署

Helm chart 默认创建一个 10Gi PVC，并启动一个常驻 toolbox Pod（`sleep infinity`），便于把配置/数据复制进去后反复执行 `perf-benchmark`。Pod 的 `/data` 同时保存日志、prepared 数据和结果数据库。

### 本地 kind/k3d 集群

先构建镜像并导入集群。下面以 amd64 节点为例；arm64 使用 `values-arm64.yaml` 和对应 tag：

```bash
docker build --platform linux/amd64 -t perf-benchmark:0.4.0-amd64 .
kind load docker-image perf-benchmark:0.4.0-amd64 --name my-cluster

helm upgrade --install perf-benchmark ./helm/perf-benchmark \
  -f ./helm/perf-benchmark/values-amd64.yaml \
  --set image.repository=perf-benchmark
```

等待 Pod 就绪并复制 OpenQA 配置和数据：

```bash
kubectl wait --for=condition=available deployment/perf-benchmark --timeout=120s
POD="$(kubectl get pod -l app.kubernetes.io/instance=perf-benchmark \
  -o jsonpath='{.items[0].metadata.name}')"
kubectl cp openqa-case.yaml "$POD:/data/openqa-case.yaml"
kubectl cp open_qa.jsonl "$POD:/data/open_qa.jsonl"

# 集群内的 Definition 应使用 /data 路径，并把协议 Activation 的 base_url 改成服务可达地址。
kubectl exec -it "$POD" -- perf-benchmark run --config /data/openqa-case.yaml
```

### 远端仓库和指定架构节点

把镜像推到 Kubernetes 节点可访问的仓库后，使用对应 values 文件安装：

```bash
helm upgrade --install perf-benchmark ./helm/perf-benchmark \
  -f ./helm/perf-benchmark/values-amd64.yaml \
  --set image.repository=registry.example.com/tools/perf-benchmark \
  --set image.tag=0.4.0-amd64 \
  --set image.pullPolicy=IfNotPresent
```

`values-amd64.yaml` 会设置 `kubernetes.io/arch: amd64`；ARM64 集群改用 `values-arm64.yaml` 和 `0.4.0-arm64`。生产环境还应按集群实际情况设置 `persistence.storageClass`、`persistence.existingClaim`、资源限制以及 `envFromSecret`（用于注入鉴权或其他环境变量）。

卸载 release 不会自动删除由 chart 创建的 PVC；确认结果和 prepared 数据已备份后，再按集群策略处理 PVC。

## 配置和工作模式导航

| 目标 | 入口 |
| --- | --- |
| 第一次运行 | [快速开始](docs/quickstart.md) |
| 当前实现能力 | [功能清单](docs/features.md) |
| 配置字段、严格校验和覆盖 | [配置](docs/configuration.md) |
| 数据格式、Profile、合成数据和缓存 | [数据集](docs/datasets.md) |
| 固定并发、RPS、历史回放和 Session | [功能清单：负载模型](docs/features.md#负载模型) |
| 指标、SQLite 事实和报告导出 | [结果](docs/results.md) |
| Web、Docker、Helm 和日志 | [运行与部署](docs/operations.md) |
| 包结构、依赖方向和运行链路 | [架构](docs/architecture.md) |

## 开发与验证

```bash
uv run pytest -q
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv lock --check
```

项目版本定义在 `pyproject.toml`，当前为 `0.4.0`。不要把真实 API key、密码、请求正文或结果数据库提交到 Git。
