# perf-benchmark 部署、使用与操作手册

这是新用户的唯一主入口。从本文开始即可；其他 README 和 `docs/` 文档只在本文明确引用时再阅读。

## 1. 先选你要做的事

| 目标 | 从哪里开始 | 是否需要真实模型 |
| --- | --- | --- |
| 拿到可运行的工具 | [对内分发](#对内分发)：Path A 源码 + uv，或 Path B 本地 Docker | 否 |
| 首次试跑，确认工具可用 | [2. 本地 Mock 首跑](#2-本地-mock-首跑) | 否 |
| 对 OpenAI-compatible 服务发压 | [3. 连接真实模型](#3-连接真实模型) | 是 |
| 在一份 YAML 中配置预热和正式压测 | [共享入口前缀池示例](../examples/corpus/cache-warmup-dataset.yaml)，[配置说明](experiments-and-control.md#一份-yaml-配置预热和正式压测)；统一使用 Executor 服务 URL，副本数与预热并发独立 | 是，功能验证可用 Mock |
| 生成离线 HTML 报告 | [5. 查看结果](#5-查看结果) | 不需要再连模型 |
| 在工作台看官方 / 验收数字 | 打开 `:8088` 默认是 Cobalt `#/dashboard`；验收数字在 [5. 查看结果](#5-查看结果) 的 `#/runs`。`/benchmarks` 可以选择 Perf 或 Eval，Eval 浏览器地址默认 `http://127.0.0.1:5001/`。要在 `:8088` 看到 Mock，见 [7.3](#73-启动平台和工具箱) | 只有发压时需要 |
| 可选诊断：Grafana、`/grafana/`、`deploy/observation` | [6. Observation 与 Trace](#6-observation-与-trace) | 否 |
| 部署远程 GPU 的 DCGM 监控 | [8. GPU 和诊断](#8-gpu-和诊断) | 是 |

工具有三个不同的运行部分：

- `perf-benchmark run`：正式发压入口，读取一份 Run YAML。这次 Run 的官方事实写入 SQLite。
- `perf-benchmark results serve`：承载 React 工作台，经 ResultReader 读取活动 SQLite 与已封存 Parquet 汇总。打开 `http://127.0.0.1:8088/` 默认进入 Cobalt `#/dashboard`（开始测试、任务中心、结果对比、Docs 和设置，以及八 Stage 流水线）。首页不展示正式分位数；Stage 示意图是流程说明，不是实测结果。官方结果和验收数字仍从任务中心 `http://127.0.0.1:8088/#/runs` 看；单次 Run 是 `#/runs/<run_id>`，请求样本是 `#/runs/<run_id>/requests`。默认命令不发压。只有本机显式加上 `--config-root`，或 Docker 显式 `bash deploy/benchmark/deploy.sh up web-start` 时，`#/control` 才能选择已有 YAML 并启动 CLI。标准 Docker 的 results 服务没有这个参数，不能从网页开跑。见 [5.3](#53-启动只读结果服务) 与 [7.5](#75-执行正式测试)。打开同一服务的 `/benchmarks` 可以选择 Perf 或 Eval。Docker Compose 的 `EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`，`EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`。本机安装依赖并构建工作台后，`scripts/start-workbench.sh` 默认通过 `http://127.0.0.1:5001/` 连接 Eval。
- Observation 平台：可选诊断。默认 `bash deploy/observation/deploy.sh up` 是 **minimal**（Grafana、Prometheus、Tempo、Alloy）。日志和 Profile 用 `up full`（再加 Loki、Pyroscope）。浏览器路径是同源 `/grafana/`。官方结果仍是 `http://127.0.0.1:8088/#/runs`，不是 `#/dashboard`，也不是 `/grafana/`。首跑和验收都不启动它。

运行期 SQLite 可靠提交正式事实，Run 收尾后自动封存同源 Parquet。SQLite 请求下钻与 Parquet 明细均保留七天，Parquet 汇总永久。验收数字以 SQLite 和工作台为准。Grafana、Trace 和 GPU 数据是独立诊断；没有这些数据，已经提交的官方结果仍然有效。

### 对内分发

对内日常使用是两条路径。Path A 用源码和 uv。Path B 用 `deploy/benchmark` 在本机构建镜像并 `up`。本项目不发布公共 PyPI 包、deb 或公开镜像。离线交付可使用同批次的 perf 与共享总首页 wheel，依赖准备要求见 [共用总首页打包](benchmark-hub.md#离线-wheelhouse)。

两条路径都须先按 [构建输入准备步骤](benchmark-hub.md#准备固定版本构建输入)，把共享 `benchmark-hub==0.1.0` wheel 和 manifest 放入 `.build/benchmark-hub/`。总首页只在共享项目维护，perf 构建时使用这份固定产物。

**Path A：源码 + uv。** 在仓库根目录执行。需要本机 Python 3.11+、[uv](https://docs.astral.sh/uv/) 和 [rustup](https://rustup.rs/)（`rust-toolchain.toml` 固定 Rust 1.87.0）。`uv sync` 在仓库根目录调用 Cargo，编译原生扩展。首跑场景写了 `observation.enabled: true`，所以这条命令带上 Observation 可选依赖：

```bash
uv sync --extra observation
uv run python -c "from perf_benchmark import _native; assert _native.now() > 0"
bash scripts/smoke-first-run.sh
```

`_native.now()` 大于 0 表示原生扩展可用。`scripts/smoke-first-run.sh` 要求最后一行 JSON 的 `status` 为 `succeeded`。步骤和失败排查见 [2. 本地 Mock 首跑](#2-本地-mock-首跑)。这次结果写在 `examples/scenarios/debug/`，不会出现在工作台。

**Path B：Docker，`deploy/benchmark` 本地 build/up。** 宿主机需要 Docker Engine 和 Compose v2，不需要本机 Python、uv 或 Rust。

```bash
cp deploy/.env.example deploy/.env
bash deploy/benchmark/deploy.sh up
bash deploy/benchmark/deploy.sh smoke
```

`up` 按宿主机架构在本地构建镜像并启动。只构建、不启动时用 `bash deploy/benchmark/deploy.sh build`。打开 `http://127.0.0.1:8088/` 默认进入 Cobalt `#/dashboard`。`smoke` 把 LongBench mock 写到 `/work/results`，并确认 `http://127.0.0.1:8088/api/runs` 的响应里有 `02-sweep-single-longbench`。这次 Run 出现在任务中心 `http://127.0.0.1:8088/#/runs`。步骤见 [7. 完整 Docker 部署](#7-完整-docker-部署)。打开 `http://127.0.0.1:8088/benchmarks` 可以选择 Perf 或 Eval。Compose 的 `EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`，浏览器跳转地址 `EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`。

`scripts/build-release.sh` 构建包含前端静态文件的 perf wheel/sdist，并在同一输出目录附带共享总首页 wheel 与 manifest；它不自动收集完整的离线依赖 wheelhouse。

## 2. 本地 Mock 首跑

### 2.1 前置条件

支持 macOS 或 Linux。需要：

- Python 3.11 或更高版本；
- [uv](https://docs.astral.sh/uv/)；
- [rustup](https://rustup.rs/)。仓库根目录的 `rust-toolchain.toml` 固定 Rust 1.87.0。源码路径的 `uv sync` 在仓库根目录调用 Cargo，rustup 读取该目录的工具链文件。Docker 路径在镜像构建时编译扩展，宿主机不需要 Rust/Cargo。

没有 rustup 时：

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
. "$HOME/.cargo/env"
```

在仓库根目录检查。`rustc --version` 应显示 `1.87.0`：

```bash
python3 --version
uv --version
rustc --version
```

安装主程序和开发依赖。本节目的场景文件写了 `observation.enabled: true`，所以一并安装 Observation 可选依赖：

```bash
uv sync --extra observation
```

确认原生扩展已经编进当前环境。下面这条退出状态为 0，且 `_native.now()` 大于 0：

```bash
uv run python -c "from perf_benchmark import _native; assert _native.now() > 0"
```

### 2.2 执行唯一推荐首跑命令

```bash
uv run --extra observation python examples/scenarios/run.py \
  02-sweep-single-longbench --smoke
```

这个命令：

1. 使用仓库内置的合成 LongBench 样例；
2. 使用已提交的 mock tokenizer `examples/scenarios/fixtures/tokenizer`；
3. 自动启动本地 Mock OpenAI-compatible 服务；
4. 缩短各并发档位的请求数；
5. 生成一个独立 SQLite；
6. 结束时自动关闭 Mock 服务。

同一条命令的检查脚本会确认最后一行 JSON 的 `status` 为 `succeeded`：

```bash
bash scripts/smoke-first-run.sh
```

开始时终端会输出：

```text
mode=mock smoke=True tokenizer=fixture database=.../examples/scenarios/debug/<本次目录>/run.db
```

结束时应看到 JSON 摘要：

```json
{"run_id": "...", "status": "succeeded", "database": ".../run.db"}
```

这次 SQLite 在 `examples/scenarios/debug/<本次目录>/run.db`。工作台默认页 `#/dashboard` 和任务中心 `http://127.0.0.1:8088/#/runs` 都不扫描该目录，只扫描容器内的 `/work/results`。只完成本节，运行列表里不会出现这次 Run。要在工作台看到一次 Mock，按 [7.3](#73-启动平台和工具箱) 执行 `bash deploy/benchmark/deploy.sh up`，再执行 `bash deploy/benchmark/deploy.sh smoke`。这条路径不执行 `bash deploy/observation/deploy.sh up`，也不打开 `/grafana/`。

`examples/scenarios/02-sweep-single-longbench.yaml` 里写了 `observation.enabled: true`，所以上面的源码命令带 `--extra observation`，让 Observer 子进程能够启动。这不要求本机有 Docker、Grafana 或可达的 OTLP 采集器。采集器缺失时，写出的 SQLite 仍是这次 Mock 的官方结果。

Mock 的 usage、延迟和 SLO 结果是合成值，只证明安装与数据流程可用，不是模型性能结果。

### 2.3 首跑失败时先查什么

```bash
uv run perf-benchmark --help
uv run python examples/scenarios/run.py --help
```

- 源码构建报告找不到 Cargo，或 Cargo 低于 1.87：安装 rustup，在仓库根目录确认 `rustc --version` 为 1.87.0，然后重跑 `uv sync --extra observation`。Path A 在本机编译扩展。Path B 的镜像在构建阶段自行编译，宿主机不需要 Cargo。不发布公共 PyPI 包或 deb；同批次离线 wheelhouse 的准备见[共用总首页打包](benchmark-hub.md)。
- `edition2024` 或 Cargo 1.83：当前 shell 的 `cargo` 没有走 rustup，或没有在仓库根目录看到 `rust-toolchain.toml`。
- Rust 模块下载失败：检查网络或显式设置 Cargo registry，然后重跑 `uv sync --extra observation`。
- `Address already in use`：端口 `18080` 被占用；结束占用该端口的进程后重试。
- Mock tokenizer 加载失败：确认 `examples/scenarios/fixtures/tokenizer/` 仍在仓库中。`--real` 使用 YAML 里的 `tokenizer_path`，正式测量才需要与模型匹配的本地目录，例如 `repository/tokenizer/qwen3-5/`。

## 3. 连接真实模型

本节只在你已经有一台 OpenAI-compatible 服务，并且能从运行 perf-benchmark 的同一环境访问它时继续。`examples/quickstart-openai.yaml` 里的 `base_url: http://127.0.0.1:8000` 和 `model: replace-with-your-model` 是占位，不表示本机 8000 端口已经连着模型。

没有这台服务时，不要下载数据集，也不要执行本节的 `perf-benchmark run`。用下面任一旁路。它们只打 Mock，不会去连接模板里的地址：

- [2. 本地 Mock 首跑](#2-本地-mock-首跑)，或在仓库根目录执行 `bash scripts/smoke-first-run.sh`。结果在 `examples/scenarios/debug/`，不会进入工作台。
- 已按 [7.3](#73-启动平台和工具箱) 执行 `bash deploy/benchmark/deploy.sh up` 之后，再执行 `bash deploy/benchmark/deploy.sh smoke`。这次写入 `/work/results`，并出现在 `http://127.0.0.1:8088/#/runs`。不必启动 Observation。

有服务时再从 3.1 往下做。

### 3.1 服务要求

下面使用 `openai-chat` Executor，目标服务需提供 OpenAI-compatible Chat Completions 接口，通常是：

```text
POST http://<host>:<port>/v1/chat/completions
```

先从运行 perf-benchmark 的同一主机或容器检查网络可达。若服务支持 Models 接口，可使用：

```bash
curl -sS http://127.0.0.1:8000/v1/models
```

新手模板通过 `api_keys: [{env: PERF_TARGET_API_KEY}]` 读取鉴权环境变量。运行前设置：

```bash
export PERF_TARGET_API_KEY='<your-api-key>'
```

不要把真实 Key 写进 YAML、URL、Header 示例、SQLite 或 Git。
服务无鉴权时将模板中的 `pipeline.executor.settings.api_keys` 改为 `[]`；配置了 Key 列表时，任何引用的环境变量缺失或为空都会在启动时失败。

### 3.2 从最小配置开始

先把开源数据集下载到本地。不要让正式 Run 在启动阶段临时从 Hub 拉取数据；这会把网络、版本变动和 cache 命中混入测试前置。

例如下载 GSM8K 的 test split 并转成本地 JSONL：

```bash
mkdir -p data
uv run python -c 'from datasets import load_dataset; load_dataset("openai/gsm8k", "main", split="test").to_json("data/gsm8k-test.jsonl", force_ascii=False)'
```

该数据集的官方页面是 [openai/gsm8k](https://huggingface.co/datasets/openai/gsm8k)。正式可复现测试应把页面上选定的 commit/revision、split、下载时间和本地文件校验值与 Run 记录一起保存。首次下载默认使用 Hub 当前版本；要固定版本时，在 `load_dataset(...)` 中增加 `revision="<commit>"`。

检查本地文件而不启动压测：

```bash
test -s data/gsm8k-test.jsonl
wc -l data/gsm8k-test.jsonl
shasum -a 256 data/gsm8k-test.jsonl
```

然后复制专用的新手模板，不要从 20 分钟、7 天或 Sweep 示例开始：

```bash
cp examples/quickstart-openai.yaml /tmp/my-benchmark.yaml
```

YAML 内的相对路径以 YAML 所在目录为基准。复制到 `/tmp` 之后，模板里的 `../data/gsm8k-test.jsonl`、`../repository/tokenizer/qwen3-5` 和 `debug/results/quickstart-001.db` 都不再指向仓库，必须改成绝对路径。`${NAME}` 不会在 YAML 字符串内自动展开。

至少修改以下值：

- `pipeline.loader.settings.data_files`：刚才下载的 JSONL 的绝对路径；
- `pipeline.executor.settings.base_url`：模型服务基地址，不含 `/v1/chat/completions`；
- `pipeline.executor.settings.model`：服务真实模型名，替换 `replace-with-your-model`；
- `pipeline.normalization.settings.tokenizer_path`：与被测模型匹配的本地 tokenizer 目录绝对路径；
- `pipeline.saver.settings.path`：本次 Run 独立的新 `.db` 绝对路径。

例如：

```yaml
pipeline:
  loader:
    settings:
      data_files: /absolute/data/gsm8k-test.jsonl
  normalization:
    settings:
      tokenizer_path: /absolute/tokenizer/your-model
  executor:
    settings:
      base_url: http://gpu-server.internal:8000
      model: your-model-name
  saver:
    settings:
      path: /absolute/results/quickstart-001.db
```

服务无鉴权时，同时把 `pipeline.executor.settings.api_keys` 改为 `[]`。没有真实服务时不要填一个猜出来的地址来试跑；回到本节开头的 Mock 旁路。确认端到端跑通后，再替换 Loader 数据路径、Normalization Plugin 和 Scheduler。

正式执行：

```bash
uv run perf-benchmark run /tmp/my-benchmark.yaml
```

### 3.3 用多个 API Key 对 AI 网关发压

`openai-chat`、`openai-completions`、`openai-responses`、`openai-embeddings` 和 `rerank` 共用 API Key 列表配置。配置放在 `pipeline.executor.settings`，只填写环境变量名：

```bash
export GATEWAY_API_KEY_A='<your-first-api-key>'
export GATEWAY_API_KEY_B='<your-second-api-key>'
```

均匀采样使用以下设置，每个列表项的被选概率相同：

```yaml
api_keys:
  - env: GATEWAY_API_KEY_A
  - env: GATEWAY_API_KEY_B
api_key_sampling: uniform
```

按权重采样时改为：

```yaml
api_keys:
  - env: GATEWAY_API_KEY_A
    weight: 3
  - env: GATEWAY_API_KEY_B
    weight: 1
api_key_sampling: weighted
```

此例每次抽取 A、B 的概率分别为 75%、25%。每个实际请求 Attempt 独立抽取，retry 会重新抽取；同一 Session 的后续 Turn 也重新抽取。预热使用同一列表和分布。比例表示随机抽样的期望，有限请求数不保证精确达到 3:1。

`api_key_sampling` 默认 `uniform`，此模式禁止填写 `weight`。`weighted` 中省略 `weight` 等于 1；权重必须是非负有限数，不能用布尔值，总权重必须大于 0 且有限，权重为 0 的条目不会被选中。所有配置条目（包括 0 权重条目）的环境变量都必须存在且非空。

列表非空时 Executor 生成 `Authorization: Bearer ...`；`extra_headers` 不能再设置 `Authorization`，Header 名称大小写不敏感。`api_keys` 默认 `[]`，不生成鉴权 Header。

完整网关模板见 [gateway-api-keys.yaml](../examples/gateway-api-keys.yaml)。按 3.2 节下载本地数据，修改网关地址、模型、tokenizer 和本次结果路径，然后运行：

```bash
uv run perf-benchmark run examples/gateway-api-keys.yaml
```

### 3.4 换成自己的数据

新用户建议先选一种已支持格式：

| 数据 | Normalization | 关键字段 | 用途 |
| --- | --- | --- | --- |
| OpenQA | `openqa` | `question`, `chatgpt_answers[0]` | 单轮问答 |
| GSM8K | `gsm8k` | `question`, `answer` | 单轮数学问答 |
| ShareGPT | `sharegpt` | `id`, `conversations` | recorded/live 多轮 |
| OpenAI 消息快照 | `openai-messages` | `id`, `token_name`, `created`, `messages` | 完整请求快照回放 |
| LongBench 项目格式 | `longbench_v1` | `question` | 指定输出预算的单轮请求 |
| BFCL v3 simple / live_simple | `bfcl` | `id`, `question`, `function` | agent / tools |
| SWE-bench Verified | `swebench_verified` | `instance_id`, `problem_statement` | agent / aicoding |
| LongBench v2 | `longbench_v2` | `_id`, `context`, `question`, `choice_A`…`choice_D`, `answer` | rag / long-context |
| LiveCodeBench lite | `livecodebench` | `question_id`, `question_title`, `question_content`, `starter_code` | coding |
| InstructCoder | `instructcoder` | `instruction`, `input`, `output` | aicoding / 投机解码 |
| IFEval | `ifeval` | `prompt` | instruction-following |
| MATH-500 | `math_500` | `problem` | math-hard |
| MBPP sanitized | `mbpp` | `prompt` | coding-synth |
| BigCodeBench v0.1.4 | `bigcodebench` | `instruct_prompt` | coding-lib |
| HotpotQA distractor | `hotpot_qa` | `question`, `context` | rag-multihop |
| Arena-Hard | `arena_hard` | `turns[0].content` | chat-hard |
| WildBench v2 | `wildbench` | `conversation_input` | chat-wild |
| MMLU-Pro | `mmlu_pro` | `question`, `options` | knowledge-mcq |
| TraceLab v0.0.2 | `tracelab` | `input_tokens_total`, `output_tokens`, `timing_events` | 长度与时间线近似回放 |
| Toucan-1.5M SFT | `toucan` | `uuid`, `messages`, `tools` | MCP 多工具轨迹 |
| Nemotron-Agentic interactive_agent | `nemotron_agentic` | `uuid`, `messages`, `tools` | 多轮 tool-use |
| Terminal-Bench 轨迹 | `terminalbench_traj` | `trial_id`, `steps` | 有文本 terminal agent 轨迹 |
| MultiHop-RAG | `multihop_rag` | `query`, `evidence_list` | 新闻跨文档 RAG |
| Global-MMLU | `global_mmlu` | `sample_id`, `question`, `option_a`…`option_d` | 多语选择题，默认 zh/test |
| ToolACE | `toolace` | `system`, `conversations` | 多轮工具调用，方括号调用留在文本 |
| DS-1000 | `ds1000` | `prompt`, `reference_code`, `metadata.problem_id` | 数据科学库编程，CC-BY-SA-4.0 |
| NuminaMath-CoT | `numinamath_cot` | `problem`, `solution` | 数学 CoT，默认 test；solution 只作 recorded |
| Hermes Function Calling v1 | `hermes_fc` | `id`, `conversations`, `tools` | 单轮工具调用，默认 `func_calling_singleturn`；`<tool_call>` 留在文本 |
| Belebele | `belebele` | `flores_passage`, `question`, `mc_answer1`…`mc_answer4` | 多语阅读选择题，默认 zho_Hans/test，CC-BY-SA-4.0 |
| FRAMES | `frames` | `Prompt`, `Answer` | 多跳事实问答，默认 test；wiki 链接只进 metadata |
| LongWriter-6k | `longwriter` | `messages` | 超长输出 OSL，默认 train；必须设 `max_rows` 或 `max_osl` |
| HelpSteer3 preference | `helpsteer3` | `context`, `response1`, `response2`, `overall_preference` | 偏好对，默认 validation / preference，CC-BY-4.0；负分记 response1，零分默认跳过 |
| CRUXEval | `cruxeval` | `code`, `input`, `output`, `id` | I/O 预测，默认 test / `predict_output`；字面量原样嵌入，不执行代码 |
| AIMO validation AIME | `aimo_validation_aime` | `problem`, `answer`, `solution` | AIME 竞赛题，默认 train；answer 与 solution 只作 recorded |
| Codeforces | `codeforces` | `title`, `description` | 竞赛题面，默认 test；必须设 `max_description_chars`；不跑 official_tests |
| Aya Dataset | `aya` | `inputs`, `targets`, `language_code` | 多语开放指令，默认 test / `zho`；demographics 配置拒绝加载 |
| OpenThoughts-114k | `openthoughts` | `system`, `conversations` | 多领域推理 CoT，默认 `default` / train；必须设 `max_rows`；metadata 配置拒绝 |
| OpenR1-Math-220k | `openr1_math` | `problem`, `generations` | 已验证 R1 数学，默认 `default` / train；必须设 `max_rows`；generations 只作 recorded |
| OpenCodeReasoning | `opencodereasoning` | `input`, `output`, `difficulty` | 竞赛编程推理，CC-BY-4.0；必须设 `max_rows` 和 `difficulty`；不执行 solution |
| OpenCodeInstruct | `opencode_instruct` | `input`, `output`, `domain` | 代码指令，CC-BY-4.0；必须设 `max_rows` 和 `domain`；不执行 unit_tests |
| AgentTrove | `agenttrove` | `conversations` | 大规模 agent 轨迹，默认 train；必须设 `max_rows`；不执行命令 |
| PubMedQA | `pubmedqa` | `question`, `context.contexts`, `long_answer` | 生物医学问答，默认 `pqa_labeled` / train；long_answer 只作 recorded |
| Chinese R1 110k | `chinese_r1` | `input`, `content`, `reasoning_content` | 中文 R1 轨迹，默认 train；必须设 `max_rows`；content 与 reasoning 只作 recorded |
| QASPER | `qasper` | `qas.question`, `abstract`, `full_text` | 论文问答，CC-BY-4.0；插件 config 是 `qasper`，默认 validation；Hub 加载用 `refs/convert/parquet`，不要跑 `qasper.py`；必须设 `max_context_chars` |
| CodeFeedback | `codefeedback` | `query`, `answer`, `lang` | 代码指令，默认 train；必须设 `max_rows`；`lang` 可选；不执行 answer |

来源 URL、许可和加载边界见 [数据集 Normalization 目录](dataset-plugins.md)。

Loader 支持 JSON/JSONL、CSV、text、Parquet 和 Arrow。`embedding` 与 `rerank` 走各自的 Normalization 和 Executor。三套 M2 场景包的可打开样本和运行命令见 [M2 场景包入口](m2-scenario-packs.md)。

对其他开源数据集，使用同一流程：

1. 先阅读数据集卡和 license，确认允许当前用途；
2. 选定明确 revision 和 split；
3. 在压测前下载或转换成本地 JSONL/Parquet/Arrow；
4. 检查文件非空、记录数、schema 和 SHA-256；
5. 将 `loader.settings.data_files` 指向本地文件；
6. 设置 `HF_HUB_OFFLINE=1` 运行正式测试，防止未预期的 Hub 访问。

```bash
HF_HUB_OFFLINE=1 uv run perf-benchmark run /tmp/my-benchmark.yaml
```

下载到本地不等于 schema 自动兼容。例如 ShareGPT 数据必须确认为 `conversations: [{from: human|gpt, value: ...}]` 且轮次交替；OpenQA 数据必须实际含有本项目适配器需要的 `question` 和 `chatgpt_answers[0]`。名称相似不代表字段相同。

### 3.4.1 工具调用内容：`dataset.tool_content`

顶层 `dataset.tool_content` 取 `send` 或 `text`，默认 `send`。`send` 不转换请求，发出的正文与引入该选项之前字节一致。`text` 在 Normalization 准备阶段把工具调用改成普通文本，并写入准备缓存；请求发送路径不再转换，也不会在 Executor 里删字段。

`text` 丢掉顶层 `tools`、`tool_choice`、`parallel_tool_calls`，不把工具 schema 写进 prompt。每条 assistant `tool_calls[i]` 追加到该条 content：原 content 与第一条 tool_call 之间是一个换行；content 为空时这条文本就是 content：

```text
[tool_call id=<id> name=<name>]
<arguments 原始字符串>
```

同一条消息里的多次调用保持原顺序，中间空一行，然后删除 `tool_calls`。`role=tool` 改为 `role=user`，content 为：

```text
[tool_result id=<tool_call_id> name=<配对到的 name>]
<原始 content；parts 数组只拼接 text>
```

配对不到 name 时省略 `name=`。缺少 id、name 或 arguments 字符串会 `ValueError`，不会静默补齐。转换后按原顺序把相邻同 role 消息用空行合并，让角色交替，不丢文本。Responses API 的 `function_call` / `function_call_output` 按同样规则变成 assistant / user 文本。`extra_body` 和 Trial 请求参数里的 `tools`、`tool_choice`、`parallel_tool_calls` 同样丢掉。

输入长度按转换后的消息重新计算，不含 tools schema，并记录相对 `send` 的差值。Run metadata 和 `execution_fingerprint` 写入 `tool_content=text` 以及转换过的 tool_call / tool_result 数量。控制台和 HTML 报告会标出这一模式。默认 `send` 不写入比较条件，和引入该选项之前、没有这个键的结果仍可放在同一组。`text` 不能与 `send` 放在同一比较组。准备缓存的身份包含 `tool_content`，升级后已有缓存会失效并在下一次准备时重建一次。以工具调用为核心的数据集（目前是 BFCL）在 `text` 下于准备阶段拒绝，错误为 `bfcl: 该数据集以工具调用为核心，请用 tool_content=send`。Responses 请求在 turn metadata 和 `execution_fingerprint` 中记录同一组 `tool_content=text` 计数。

离线 `dataset generate` 接受同一个 `dataset.tool_content`。默认 `send` 的生成包与未设置该键时一致。`text` 在长度拟合之后改写写出的请求，并在 manifest 里记录转换计数和输入 token 差值。

### 3.5 每条源记录携带不同的 HTTP Header

所有内置的逐记录 Normalization 都读取源记录顶层可选的 `headers` 字典，无需新增配置。它适合为网关请求设置不同的租户、路由或业务标签。例如以下两条 OpenAI 请求快照：

```jsonl
{"id":"tenant-a-1","token_name":"tenant-a","created":"2026-10-14T00:00:00Z","messages":[{"role":"user","content":"Reply with OK."}],"usage":{"prompt_tokens":8,"completion_tokens":0},"headers":{"X-Tenant":"tenant-a","X-Route":"interactive"}}
{"id":"tenant-b-1","token_name":"tenant-b","created":"2026-10-14T00:00:01Z","messages":[{"role":"user","content":"Reply with OK."}],"usage":{"prompt_tokens":8,"completion_tokens":0},"headers":{"X-Tenant":"tenant-b","X-Workload":"batch","X-Route":null}}
```

共用 Header 仍放在全局 Executor 设置中：

```yaml
pipeline:
  executor:
    plugin: openai-chat
    settings:
      base_url: http://127.0.0.1:8000
      model: mock-model
      extra_headers:
        X-Test-Suite: gateway-headers
```

第一条请求会携带 `X-Test-Suite`、`X-Tenant: tenant-a`、`X-Route: interactive`；第二条会携带同一个 `X-Test-Suite`，以及 `X-Tenant: tenant-b`、`X-Workload: batch`。各记录的 Header 集合分别保留；JSON/Arrow 中值为 `null` 的条目不发送，因此 Arrow 为其他记录补齐的缺失字段不会变成 HTTP Header。省略 `headers` 或设为 `null` 表示该记录没有附加 Header。

全局 `extra_headers` 与记录 `headers` 只做增量合并，不覆盖已有字段。同名 Header 按大小写不敏感规则检查，重复会报错。名称和非 `null` 条目的值必须是合法的 HTTP 字符串；`Content-Type`、`Content-Length`、`Host` 由工具管理，不能通过这些字典设置。启用 API Key 列表时也不能设置 `Authorization`；启用请求 Trace 时不能设置 `traceparent`、`tracestate`。

源记录的 Header 存在临时 BlobStore 中，用于发送请求，不放进请求 JSON body、metadata、Hook snapshot、SQLite 或结果 artifact。重试保持该记录的附加 Header 不变；配置了 API Key 列表时，每次 Attempt 仍会独立抽取 API Key。

可运行示例见 [dataset-headers.yaml](../examples/dataset-headers.yaml) 和 [dataset-headers.jsonl](../examples/data/dataset-headers.jsonl)。示例使用源记录声明的 token 数，不需要本地 tokenizer；这些声明用于准备请求画像，正式请求的 token 实测仍以目标服务响应的 usage 为准。在另一个终端启动 Mock 服务：

```bash
uv run python examples/scenarios/mock_server.py
```

然后运行：

```bash
uv run perf-benchmark run examples/dataset-headers.yaml
```

### 3.6 给结构化 Chat 加一条 system prompt

`openai-chat` 可以用 `system_prompt` 或 `system_prompt_file`（二选一）给每个结构化 Session 的请求加一条 system。这是 AIPerf [#1328](https://github.com/ai-dynamo/aiperf/pull/1328) `3fc7d4c542` 的等价配置，**不在** PyPI `aiperf==0.13.0`。

`recorded` / `live` 会把这段文字放进实际发出的 `messages`。数据集里已经有领先 system 时，两段并成一条，中间空一行，不会发两份。`context_mode=snapshot` 的原样正文（OpenQA、消息快照、单轮 ShareGPT）不会套这个 formatter；只要任意 Turn 是 snapshot，Run 在开始发请求前失败。把 system 写进 trace 正文，或改用 ShareGPT `multi_turn` 这类结构化 Turn。

`openai-responses` 只有 snapshot，没有这项合并。字段、文件路径和 token 估计见 [raw payload 与 system prompt](aiperf-raw-payload-system-prompt.md)。

## 4. 读懂一份 Run YAML

每份配置都选择固定的八个 Stage：

```text
loader -> normalization -> selector -> executor
       -> scheduler -> metrics -> saver -> exporter
```

| Stage | 新用户只需理解什么 |
| --- | --- |
| loader | 从哪里读数据 |
| normalization | 数据如何变成 Session/Turn |
| selector | 选哪些 Session/Turn |
| executor | 请求发给哪个模型服务 |
| scheduler | 并发、速率、时长、重试和取消策略 |
| metrics | 公式和统计窗口 |
| saver | 权威 SQLite 的路径 |
| exporter | 必选终端表格，以及可选的 HTML 等附加输出 |

常见 Scheduler 选择：

| 需求 | Plugin | 主要配置 |
| --- | --- | --- |
| 单轮固定并发 | `turn-closed-loop` | `max_concurrency` |
| 多轮固定并发 | `session-closed-loop` | `max_active_sessions`, `max_concurrency` |
| 单轮固定到达率 | `turn-open-loop` | `request_rate` |
| 多轮会话/请求双速率 | `session-open-loop` | `session_rate`, `request_rate` |

[#50](https://github.com/Loading-Universe/perf-benchmark/pull/50) 将四个 Scheduler 改成上表中的名称。旧名称没有保留为别名。Run YAML 的 `scheduler.plugin` 仍写旧名称时，启动查找抛出 `PluginNotFound`，错误信息为 `plugin not found: scheduler:<旧名称>; renamed to <新名称>`（[#56](https://github.com/Loading-Universe/perf-benchmark/pull/56)）。把配置改成新名称后再运行。

| 旧名称 | 新名称 |
| --- | --- |
| `single-turn-closed-loop` | `turn-closed-loop` |
| `single-turn-open-loop` | `turn-open-loop` |
| `multi-turn-closed-loop` | `session-closed-loop` |
| `multi-turn-open-loop` | `session-open-loop` |

新用户应先使用固定并发。Sweep、自适应 SLO 搜索、概率重试/取消、开环和多轮都应在基础 Run 成功后再开启。

所有字段、默认值和互斥关系只查 [全参数配置说明](../examples/config-reference.yaml)。不要把该文件整份复制为日常配置；它是字典，不是最小模板。

## 5. 查看结果

官方数字和验收数字来自本次 Run 的 SQLite，以及工作台经 ResultReader 读出的同一份事实。打开 `http://127.0.0.1:8088/` 默认进入 Cobalt `#/dashboard`。首页不展示正式分位数；Stage 示意图是流程说明，不是实测结果。官方结果入口仍是任务中心 `http://127.0.0.1:8088/#/runs`。终端 Console 和离线 HTML 也读这份结果。`/grafana/` 与 `deploy/observation` 是可选诊断，用来看服务、GPU、Trace、日志和 profiling。它们不是官方结果入口，也不是默认推荐栈。首跑按 [2](#2-本地-mock-首跑) 或 [7.3](#73-启动平台和工具箱) 的 `deploy/benchmark/deploy.sh smoke` 即可，不必启动 Observation。

工作台矩阵、结果图和离线报告里的 P50 / P90 / P95 / P99 是 SQLite 正式分位数。Grafana 面板上的分位数来自 Prometheus [`histogram_quantile`](https://prometheus.io/docs/prometheus/latest/querying/functions/#histogram_quantile)，按直方图桶估算。桶宽和聚合窗口都可以让这个估算和 SQLite 正式分位数不一致。禁止把 Grafana 面板分位数当作验收或门禁标准。直方图桶见 [Observation](observation.md) 的 “Prometheus / Grafana 语义”。

没有 Docker、诊断端口冲突、缺少 `observation` extra，或采集器 / OTLP 不可达，都不否定已经写入 SQLite 的官方结果。缺诊断不是压测失败。产品默认 `observation.enabled: false`（`examples/quickstart-openai.yaml`）。只有需要上述诊断时，才把 `observation.enabled` 设为 `true`，并另行启动 `deploy/observation`。若某份 YAML 已经写成 `enabled: true`，缺少 extra 或 Observer 绑定端口在发压前冲突，会在发压前失败，这次不会写出新的官方结果；此前已经提交的 SQLite 仍然有效。OTLP 或采集器在运行中不可达只影响诊断导出。

### 5.1 终端结果

默认 `console` Exporter 在 Run 结束后输出 Run/Trial 指标表。CLI 最后输出 `run_id`、`status`、`metrics` 和 `artifacts`。

退出码：

- `0`：Run 成功完成；
- `1`：Run 结束但终态不是 `succeeded`；
- `2`：配置、文件、依赖或 Pipeline 启动失败。

Run 成功不等于所有 SLO 通过。使用 Sweep 时还要查看每条 SLO 证据和搜索终态。

传入 `--goodput ttft:<ms> tpot:<ms> e2el:<ms>` 时，console 的 overall 另打印 Goodput 块：`request_goodput`、`output_token_goodput`、联合 `slo_attainment`，以及已列出目标的达标比例和 conforming / determined 计数。失败计入未达标；取消排除；成功请求缺少某项测量时只退出该项和联合分母。达标输出 token 速率只累加同时满足全部已列 SLO 的成功请求的服务端 completion token。不传则没有这块，已有输出不变。它不改 TTFT / ITL / TPOT / E2E 公式。YAML `metrics.settings.goodput.rules` 仍是 `goodput_rate` / `goodput_percentage`。

#### 在同一次 Chat 压测中查看 AISBench 口径

对 `openai-chat` 的流式或非流式请求，在现有配置中开启：

```yaml
pipeline:
  metrics:
    plugin: standard
    settings:
      aisbench: true
```

运行原有压测命令。Console 在每个 Trial 显示 AISBench 的 total 和 stable 表，SQLite 和封存汇总分别以 `aisbench_total`、`aisbench_stable` 保存这两个窗口。原有 overall、hold 和 steady 窗口仍使用 standard 公式。读取指定 Trial 的例子：

```python
scope = {"scope": "trial", "scope_id": trial_id}
for window in ("aisbench_total", "aisbench_stable"):
    rows = reader.metric_points(run_id, **scope, window=window)
    print(window, rows["TTFT"]["statistics"], rows["TTFT"]["statistic_metadata"]["N"])
```

参考版本固定为 AISBench `5205238` 的默认统计列。每个 profiling Turn 只计最终尝试。首个 JSON 数据帧可以是 role，末帧可以是 usage；DONE 不计入参考时钟。一个网络读取包含多帧时，客户端为它们保留相同接收时点。区间分布按帧池化，其 N 按上游规则数有非零间隔的请求。TTFT、E2EL、TPOT 和 ITL 在这两张表中均以 ms 展示。stable 从第二次由请求启动达到配置并发上限起选样，样本不足时记录原因。

参考表沿用该版 Chat 客户端的最后一个非空 `usage` 对象。后到的对象只有 `prompt_tokens` 时，先前的 `completion_tokens` 会失效。缺失、null 或为 0 的计数触发上游分词回退。需要复现这类运行时，在 `pipeline.executor.settings.aisbench_tokenizer_path` 指向 AISBench 使用的同一套本地 tokenizer 和模板。工具在接收时钟冻结后对实际发送的 messages 和收到的 prediction 分词。已返回的正数优先。依赖分词的数值标记来源 `aisbench_tokenizer`，Trial 诊断按窗口分别记录需要输入、输出回退的请求数。缺少本地 tokenizer 时，受影响字段保留 unavailable 原因，可核实的请求数、计时和 N 仍能读取。

若服务返回负数、浮点数或字符串作为 token 计数，依赖这个字段的统计项标明 `invalid_input_usage` 或 `invalid_output_usage`。前次失败尝试有无法重建的响应时，只有后来明确覆盖的 usage 可以恢复相应计数；仅有最终一次的文本不足以重分整条 prediction。

这两张表用于单个 Trial 的结果对照。SLO 和重复实验继续使用已有的 standard 统计。上游 stable 在有失败请求时可能用成功明细中的位置索引整批状态，参考表沿用该行为；核对真实失败与重试时请读 Turn 和 Attempt。参考范围是相同请求身份、终态、帧顺序、输入和时钟下的 Chat 报表。单独两次发压的调度、收包时间和缓存状态会影响结果。合法 SSE 中以 id 或注释开头、同一事件内又有 data 的情况按上游跳过。仅含 role、usage、DONE 而没有任何输出的响应可能在两端得到不同终态；专用协议与异常响应的成功判定需分别核对。[参考端验收](../benchmarks/cross_tool_runners/evalscope-aisbench.md#固定-aisbench-源码的逐字段验收)

### 5.2 离线 HTML

对已经完成的 SQLite 生成报告：

```bash
uv run perf-benchmark report /absolute/results/run-001.db \
  --output /absolute/results/run-001.html
```

若已部署 Grafana，可增加跳转入口：

```bash
uv run perf-benchmark report /absolute/results/run-001.db \
  --output /absolute/results/run-001.html \
  --grafana-url http://127.0.0.1:3000
```

`--grafana-url` 只在 HTML 里加一条诊断跳转。报告里的正式分位数仍来自 SQLite，不读取 Grafana 面板。

也可在 Run YAML 的 `pipeline.exporter.plugins` 中追加 `html`，让报告在 Run 收尾时自动生成。Console 始终先输出；HTML 与 telemetry 是附加 Exporter，不能替换 console，也不得再登记 console。

对外分享用另一份骨架，不改上面的对内 HTML，也不替代 Observation。在 `pipeline.exporter.plugins` 中追加 `shareable` 后，Run 结束写出 Markdown 和 HTML。SLO 阈值单元格固定为 `PENDING`。章节、脱敏默认和示例见 [对外可分享结果报告](shareable-report.md)；可运行配置是 [examples/shareable/export.yaml](../examples/shareable/export.yaml)。

```yaml
exporter:
  plugins:
    - plugin: shareable
      settings:
        output: results/shareable-report
```

`output` 是目录，相对 Run YAML 所在目录。产物是该目录下的 `report.md` 与 `report.html`。`perf-benchmark report` 仍然只生成对内 HTML。

### 5.3 启动只读结果服务

```bash
uv run perf-benchmark results serve \
  --root /absolute/results \
  --host 127.0.0.1 \
  --port 8088
```

它扫描 `--root` 下的 SQLite 和完整 Parquet archive，同一来源只登记一次；明细删除后仍能读取永久汇总。上面这条命令不带 `--config-root`，不启动测试、不修改结果。Prometheus/Loki/Tempo URL 只用于查询外部诊断证据，都可使用默认值。这些地址不可达时，`#/runs` 上的官方结果仍然可读。
打开 `http://127.0.0.1:8088/` 会进入 Cobalt `#/dashboard`。浏览 Run、请求、曲线及比较请打开 `http://127.0.0.1:8088/#/runs`。这是官方结果入口。同一服务的 `/benchmarks` 可以选择 Perf 或 Eval。本机安装依赖并构建工作台后，可运行 `scripts/start-workbench.sh`，默认通过 `http://127.0.0.1:5001/` 连接 Eval（`EVAL_BENCHMARK_INTERNAL_URL` 与 `EVAL_BENCHMARK_PUBLIC_URL` 都是这个地址）。Docker Compose 的探测地址默认为 `http://eval-benchmark:5000/`，浏览器跳转默认为 `http://127.0.0.1:5001/`。源码运行先按[工作台说明](workbench.md)构建静态资源。标准 Docker 镜像带上这些静态资源；Nginx 仅在 Observation 已启动时才能打开同源 `/grafana/`。

未提供 `--config-root` 时，`#/control` 是只读查看，`/api/control/*` 不存在。要在网页上选已有 YAML 并开跑，给同一命令加上 `--config-root /absolute/configs`，打开 `http://127.0.0.1:8088/#/control`。启动页可以把一份 YAML 导入配置目录根；导入不启动测试。启动立刻返回的是进程句柄，不是 Run ID。页面上的「启动请求已受理」只表示启动请求已被接受，不表示测试成功。留在该页且不更换配置、不离开时，只跟随这一次受理的任务；Saver 写出可读身份后进入 `#/runs/<run_id>`。更换配置、离开页面，或进程退出仍没有 `run_id` 时，不自动跳转，也不自动重试。已有 `run_id` 的记录仍提供「查看测试结果」。关闭网页不取消 Run；取消发送 SIGINT，「取消请求已提交」只表示取消已提交。本地同时运行的进程默认最多 8 个。关掉这个结果服务会取消它自己启动的进程；重启不接管旧 PID。步骤见[工作台说明](workbench.md#从网页启动一次-run)。

标准 Docker 的 `results` 容器不传 `--config-root`，并且只读挂载结果卷，因此不能从网页开跑。容器里的正式 Run 仍在工具箱中执行，见 [7.5](#75-执行正式测试)。要让同一个 `:8088` 工作台从网页开跑，须显式 `bash deploy/benchmark/deploy.sh up web-start`：`results` 可写 `/work/results`，命令带 `--config-root /work/config`，并挂上配置、数据、tokenizer 与 `PERF_TARGET_API_KEY`。`deploy/.env` 不能代替这个命令。契约与本机相同：启动返回进程句柄；留在启动页且不更换配置时，可读的 `run_id` 出现后进入 `#/runs/<run_id>`。`/benchmarks` 仍可选择 Perf 或 Eval；Eval 地址与 [7.3](#73-启动平台和工具箱) 相同，不随这条命令改变。差别见 [7.5](#75-执行正式测试) 和[工作台说明](workbench.md#docker-网页起-run)。

## 6. Observation 与 Trace

本节是可选诊断。产品默认是 `observation.enabled: false`，见 `examples/quickstart-openai.yaml`。首跑、工作台官方数字和验收都不依赖本节。只有要采集运行中资源、请求 Trace，或打开 `/grafana/` 时，才把 `enabled` 设为 `true`，并按 [7.3](#73-启动平台和工具箱) 启动 `deploy/observation`。诊断起不来时的结果边界见 [5. 查看结果](#5-查看结果)。

官方结果始终是 SQLite。打开 `http://127.0.0.1:8088/` 默认进入 Cobalt `#/dashboard`；结果列表入口是 `http://127.0.0.1:8088/#/runs`。Grafana 与 `deploy/observation` 只做可选排查，不是录取来源，也不改变 `observation.enabled` 的默认值。

默认 `bash deploy/observation/deploy.sh up` 只启动 **minimal**：Grafana、Prometheus、Tempo、Alloy。它不启动 Loki、Pyroscope，也不向宿主机发布 3100、4040、9999。健康检查只等待已经启动的进程。minimal 足够查看 Prometheus 指标、Tempo Trace 和同源 `/grafana/`。

只用工作台的 Run 资源诊断时，显式执行 `bash deploy/observation/deploy.sh up direct`。此档位只启动 Prometheus，复用原有动态目标并直接抓取。参见[观测平台运维](../deploy/observation/README.md)。

日志、pprof 和 Profile SDK 需要 **full**：

```bash
bash deploy/observation/deploy.sh up full
```

full 仍是同一个容器、同一份镜像和同一个数据卷，再启动 Loki 与 Pyroscope，并发布 3100（Loki）、4040（Pyroscope）、9999（Profile SDK）。六进程行为与原先的完整诊断栈一致。

Observation 没启动，或只启动了 minimal，都不使已经写入的官方结果失效。minimal 下 `/grafana/` 可以打开；依赖 Loki 或 Pyroscope 的面板显示缺失，不把缺失填成零。

### 6.1 工作台到 Grafana 的身份跳转

官方结果仍是 `http://127.0.0.1:8088/#/runs`。`#/dashboard` 不代替这份列表。下面的链接只在可选诊断已配置时出现，不把 Grafana 变成验收入口，也不改变 `observation.enabled` 的默认值。

「监控与排查」的分类是推理服务、GPU、工具自身、日志和 CPU 分析，没有 Nsight。前三类先显示该组原生趋势，实时 GPU 数值来自 DCGM，不依赖 iframe。日志、CPU 分析，以及展开「高级诊断：完整 Grafana 看板」之后，才在配置了浏览器可达的 `grafana_url` 且该 Run 仍在七天诊断保留期内挂载 iframe。完整看板默认收起。地址是 `{grafana_url}/d/perf-run`，并与工作台当前选择一致：

| 参数 | 含义 |
| --- | --- |
| `var-run` | 当前 Run ID |
| `var-trial` | 当前 Trial ID；未选择 Trial 时为 `$__all` |
| `from` / `to` | 当前时段的毫秒时间戳；未手选时使用该 Run 的起止，进行中的结束为 `now` |
| `timezone` | 浏览器 IANA 时区 |

内嵌页另外固定 `kiosk=1` 与 `theme=dark`。

请求详情里的「查看请求链路」或「查看本次执行链路」打开 `{grafana_url}/explore`。链接带当前 Run 的 `var-run`、该请求所属 Trial 的 `var-trial`（页面和请求都没有 Trial 时为 `$__all`）、工作台已选的 `from`/`to`，以及 `timezone`。`panes.workbench.queries[0].query` 是该 Turn 或该 Attempt 已记录的 Trace ID，同一对象上的 `turn_id` 与 Attempt 的 `attempt` 标明这条链路属于哪一次执行；`panes.workbench.range` 使用工作台已选时段，未选时保留该请求自己的起止。返回请求详情保留 `selected_turn`。Grafana 仍按 Trace ID 打开这条 Trace，其中包含 `benchmark.turn` 与 `benchmark.attempt` Span。

Session 不是 Grafana 变量。请求页的会话 ID 只筛选工作台里的请求记录，深链不写 `var-session`。看板按 Run、Trial 和时段查看。

没有 `grafana_url`，或诊断已超出七天保留期时，不挂载 iframe，并写明不可用原因。`:8088` 上的正式 Run、请求和汇总仍然可读。Grafana 面板上的 Prometheus `histogram_quantile` 分位数是估算，不是验收数字。

交互式终端可直接运行 `uv run --extra observation perf-benchmark run /tmp/my-benchmark.yaml --tui`。
这会自动开启基础 Observer，在独立 Rich 进程显示 SQLite 已提交请求计数、正式指标点和低频资源诊断；
`q` 只关闭界面，`Ctrl+C` 取消 Run。配置了 `observation.targets.gpu` 时按 `g` 查看 GPU，
Prometheus 不在默认地址时添加 `--prometheus-url http://HOST:9090`。详情见 [Observation](observation.md)。

最小开启方式：

```yaml
observation:
  enabled: true
  trace_mode: benchmark
  trace_export: true
```

- `enabled: true`：启动每 Run Observer，读取已提交 SQLite，提供基础采集。
- `trace_mode: benchmark`：默认不生成请求 TraceContext、不注入 `traceparent`、不导出 Span。
- `trace_mode: observe`：按 `sample_rate` 采样概要，并保留错误、重试和限速慢请求概要。
- `trace_mode: debug`：100% 采样；后台最多保留每请求前 512 个输出事件，不采集正文。
- `trace_export: false`：保留身份与 SDK Span 构建，关闭 OTLP exporter/网络导出，仅用于开销校准。
- 需要请求 Trace 时才改为 `true`，并配置可达的 `otlp_endpoint`。

`sample_rate: 1.0` 表示普通 Trace 100% head sampling，不表示保存请求/响应正文，也不取消输出时间戳的有界保留上限。

`observation.targets` 只用于把本 Run 与引擎 `/metrics`、DCGM 或 pprof 目标关联。它不是模型请求地址；发压地址始终是 `pipeline.executor.settings.base_url`。

不部署 Grafana 时也可单独对已有数据库启动 Observer：

```bash
uv run --extra observation perf-benchmark observe /absolute/results/run-001.db \
  --config examples/observation/observe.yaml
```

## 7. 完整 Docker 部署

本节是对内分发的 Path B：在本机用 `deploy/benchmark` 构建并启动。官方命令是 `bash deploy/benchmark/deploy.sh up`。打开 `http://127.0.0.1:8088/` 默认进入 Cobalt `#/dashboard`；任务中心是 `http://127.0.0.1:8088/#/runs`。`/benchmarks` 可以选择 Perf 或 Eval，Eval 地址见 [7.3](#73-启动平台和工具箱)。只构建镜像时用 `bash deploy/benchmark/deploy.sh build`。

Docker 方案包含三类进程：

| 组件 | 做什么 | 是否常驻 |
| --- | --- | --- |
| `perf-observation` | 可选诊断。默认 minimal：Alloy、Prometheus、Tempo、Grafana。`up full` 再加 Loki、Pyroscope | 只有要诊断时启动 |
| `perf-benchmark` | 进入后手动执行 `perf-benchmark run` 的工具箱 | 是，但不会自动发压 |
| `results` | 读取 `/work/results` 中的 SQLite/Parquet，提供工作台 API | 是 |
| `workbench` | Nginx，把 `127.0.0.1:8088` 转到 results；Observation 已启动时把 `/grafana/` 转到 Grafana | 是 |

### 7.1 宿主机前置

- Docker Engine；
- Docker Compose v2；
- 首次构建时可访问镜像仓库、PyPI 和 Rust 模块代理。

宿主机不需要安装 Python、uv 或 Rust。

`bash deploy/benchmark/deploy.sh` 按宿主机架构构建并运行：Apple Silicon（`arm64` / `aarch64`）使用 `linux/arm64`，x86_64 使用 `linux/amd64`。脚本把本次进程的 `DOCKER_DEFAULT_PLATFORM` 设成同一值，避免 shell 里残留的 `linux/amd64` 让 Mac 在模拟下加载 x86_64 的 `perf_benchmark._native`。不需要单独安装 `docker buildx`；Compose v2 自带的 BuildKit 会传入 `TARGETARCH`。linux/arm64 编译扩展时使用 Rust `target-cpu=generic`，不传 `target-cpu=native`。镜像构建结束时核对扩展的 ELF 与容器架构一致，先导入 `_native` 并调用 `now()`，再导入 Paramiko、SciPy 和 Pillow。

Apple Silicon 上的 Linux 虚拟机有时会宣告 SVE/SVE2，但执行 `cntb` 会收到 SIGILL。镜像里的 `sve-probe` 只在 aarch64 且 HWCAP 带有 SVE 或 SVE2 时执行这条指令；只有指令故障才设置 `OPENSSL_armcap=0`，让 Paramiko 依赖的 OpenSSL 跳过 ARM 分派。没有这些能力位、探测成功，或架构不是 aarch64 时不设置该变量。请求计时不使用这个库。

手工构建时带上同一平台。Apple Silicon：

```bash
docker build --platform linux/arm64 -f deploy/benchmark/Dockerfile -t perf-benchmark:local .
```

x86_64 把 `linux/arm64` 换成 `linux/amd64`。本地 `up` 只构建宿主机这一种架构。

### 7.2 初始化

```bash
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

编辑 `deploy/.env`。只看官方结果时可以先不改 Grafana 密码。要启动 `deploy/observation` 时，至少把下面的占位密码换成随机长密码：

```text
GRAFANA_ADMIN_PASSWORD='replace-with-a-long-random-password'
```

如果数据、tokenizer 或配置不在默认目录，在 `.env` 中填宿主机绝对路径：

```text
BENCHMARK_CONFIG=/absolute/configs
BENCHMARK_DATA=/absolute/data
BENCHMARK_TOKENIZER=/absolute/tokenizer
```

### 7.3 启动平台和工具箱

官方结果只需要工具箱和工作台。先执行：

```bash
bash deploy/benchmark/deploy.sh up
```

检查：

```bash
bash deploy/benchmark/deploy.sh status
```

打开：

```text
http://127.0.0.1:8088/
```

默认进入 Cobalt `#/dashboard`。任务中心运行列表是 `http://127.0.0.1:8088/#/runs`。此时该列表为空。打开 `http://127.0.0.1:8088/benchmarks` 可以选择 Perf 或 Eval。Compose 通过共享的 `OBSERVATION_NETWORK` 探测 Eval，`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`。`EVAL_BENCHMARK_PUBLIC_URL` 是浏览器跳转地址，默认为 `http://127.0.0.1:5001/`。通过反向代理访问或修改 Eval 宿主机端口时，设置实际公开地址。本机安装依赖并构建工作台后，可运行 `scripts/start-workbench.sh`，默认通过 `http://127.0.0.1:5001/` 连接 Eval。第 2 节的本机 Mock 把 SQLite 写在 `examples/scenarios/debug/`；容器里直接跑场景脚本也写在该目录。工作台只扫描 `/work/results`，所以那两次结果不会出现在 `#/dashboard` 或 `#/runs` 上。要让 `:8088/#/runs` 看到一次成功 Run，且不启动 Observation：

```bash
bash deploy/benchmark/deploy.sh smoke
```

该命令在工具箱里执行同一条 LongBench mock smoke，把数据库写到 `/work/results`，然后请求 `http://127.0.0.1:8088/api/runs` 并确认响应里有 `02-sweep-single-longbench`。页面地址仍是上面的 `#/runs`。这条 smoke 不执行 `bash deploy/observation/deploy.sh up`。

`/grafana/` 和 `deploy/observation` 是可选诊断，不是默认推荐栈，也不是验收入口。官方结果仍是任务中心 `http://127.0.0.1:8088/#/runs`，不是 `#/dashboard` 上的流程示意图。需要同页“监控与排查”时，先把 `deploy/.env` 里的 `GRAFANA_ADMIN_PASSWORD` 换成随机长密码。下面这条是 **minimal**，只启动 Grafana、Prometheus、Tempo、Alloy：

```bash
bash deploy/observation/deploy.sh up
bash deploy/observation/deploy.sh status
docker exec perf-observation supervisorctl status
```

要查看日志或采集 Profile 时，改用 full。它再启动 Loki、Pyroscope，并发布 3100、4040、9999：

```bash
bash deploy/observation/deploy.sh up full
```

诊断栈没起来、只启动了 minimal、端口被占用，或浏览器打不开 `/grafana/`，都不使 smoke 写入的 SQLite 失效。minimal 下 `/grafana/` 可以打开；缺 Loki 或 Pyroscope 的面板显示缺失，不填零。Grafana 登录留在同页 iframe 里。`WORKBENCH_PUBLIC_URL` 指定浏览器公开 origin，默认 `http://127.0.0.1:8088`，标准部署只支持根路径；从另一台电脑访问需使用 SSH 隧道或把该 loopback 端口放在保留 `/`、`/grafana/` 和 WebSocket 的反向代理后。详细设置见[Docker 运维](../deploy/README.md)及[工作台说明](workbench.md)。

### 7.4 准备容器内的运行文件

默认挂载关系：

| 宿主机 | 容器 | 用途 |
| --- | --- | --- |
| `deploy/benchmark/config/` | `/work/config/` | Run YAML |
| `deploy/data/` | `/work/data/` | 数据，只读 |
| `deploy/tokenizer/` | `/work/tokenizer/` | tokenizer，只读 |
| Docker named volume | `/work/results/` | SQLite 和 cache |
| `deploy/observation/logs/` | `/work/logs/` | Benchmark 文件日志 |

开源数据集也应先在宿主机下载和校验，再放入 `BENCHMARK_DATA` 指定的目录。容器内的正式 Run 只读 `/work/data/`，不应在发压启动阶段临时下载数据。

第一次启动会在宿主机配置目录创建 `run.yaml`。编辑它，至少确认：

```yaml
pipeline:
  loader:
    settings:
      data_files: [/work/data/requests.jsonl]
  normalization:
    settings:
      tokenizer_path: /work/tokenizer
  executor:
    settings:
      base_url: http://gpu-server.internal:8000
      model: model-a
  saver:
    settings:
      path: /work/results/run-001.db
```

`model-a` 只是说明中的占位符，必须换成真实模型名。容器连远程模型时不能填 `localhost`，必须填容器可达的 DNS 名或 IP。

每次 Run 使用新的 SQLite 路径，例如 `run-002.db`。不要用旧数据库做断点续跑。

### 7.5 执行正式测试

```bash
docker exec -it perf-benchmark bash
perf-benchmark run /work/config/run.yaml 2>/work/logs/run-001.log
```

部署脚本只启动工具箱，不会自动发压。按 Ctrl-C 取消当前 Run 后要等待正常收尾；不要用停容器代替 Run 取消。标准工作台不能代替这条命令：`bash deploy/benchmark/deploy.sh up` 的 `results` 服务没有 `--config-root`，结果目录在该容器里只读，`#/control` 只作只读查看，`POST /api/control/*` 不可用，不会启动 Run。

### 7.5.1 Docker 网页起 Run

要在 `http://127.0.0.1:8088/#/control` 选择已有 YAML 并开跑，显式执行：

```bash
bash deploy/benchmark/deploy.sh up web-start
```

`up web-start` 仍打开同一工作台。`http://127.0.0.1:8088/benchmarks` 可以选择 Perf 或 Eval。`EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`，`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`。

这在标准 `deploy/benchmark/compose.yaml` 之外再加载 `deploy/benchmark/compose.web-start.yaml`。`deploy/.env` 里的变量不能打开这条路径；再执行不带 `web-start` 的 `up` 会回到标准只读 `results`。

| | 标准只读 `up` | `up web-start` |
| --- | --- | --- |
| Compose | 仅 `compose.yaml` | 再加上 `compose.web-start.yaml` |
| `results` 命令 | 无 `--config-root` | `--config-root /work/config` |
| 结果卷 | `workspace:/work:ro` | `volumes: !override` 换成 `workspace:/work`，`/work/results` 可写 |
| 挂载 | `results` 看不到宿主机 config/data/tokenizer | 与工具箱相同：`/work/config`、`/work/data`（只读）、`/work/tokenizer`（只读）、`/work/targets`、`/work/logs` |
| 环境 | `results` 无 `PERF_TARGET_API_KEY` | 传入与工具箱相同的 `PERF_TARGET_API_KEY` |

YAML 使用容器路径，例如 `/work/data/requests.jsonl` 和 `/work/tokenizer`。网页启动忽略 YAML 里的 saver 路径，把 SQLite 写到 `/work/results/<进程句柄>.sqlite`。

`GET /api/workbench` 的 `control_enabled` 为 true。「启动测试」是同源 `POST /api/control/start`。响应里的 `id` 是进程句柄，不是 Run ID。「启动请求已受理」只表示请求已被接受。留在启动页且不更换配置时，`GET /api/control/jobs` 写出可读 `run_id` 后进入 `#/runs/<run_id>`；离开后再用该记录的「查看测试结果」。任务中心列出同一任务。关闭网页不取消 Run。取消发送 SIGINT 并等待收尾；「取消请求已提交」只表示取消已提交。同时运行的进程默认最多 8 个，满员时拒绝新建。停掉 `results` 会取消它自己启动的进程；`stop_grace_period` 为 60 秒。再次启动不接管旧 PID。

结果根只读、配置目录缺失或不可读、无法执行 CLI 时，页面或 API 写明原因，不返回成功句柄。标准只读部署下 `#/control` 仍是只读查看。完整步骤见[工作台说明](workbench.md#docker-网页起-run)。

### 7.6 停止

所有 Run 完全结束后：

```bash
bash deploy/benchmark/deploy.sh stop
```

若本次启动过诊断平台，再执行：

```bash
bash deploy/observation/deploy.sh stop
```

这两个命令不删除 Docker volume。它们也不负责备份或清理历史结果。

### 7.7 备份结果

只在 Run writer 关闭后复制结果：

```bash
mkdir -p deploy/results/run-001
docker cp perf-benchmark:/work/results/. deploy/results/run-001/
```

不要只复制一个正在写入的 `.db`；SQLite WAL 可能还包含未合并数据。正式 SQLite 应位于 Docker 本地 volume，不要放在 NFS/SMB 等网络文件系统上。

## 8. GPU 和诊断

### 8.1 DCGM 的位置

DCGM Exporter 应部署在 GPU/推理服务器上，而不是 Benchmark 跳板机上。Run YAML 中的 `observation.targets.gpu` 只声明抓取目标，不会安装或启动 DCGM。

### 8.2 SSH 远程部署

在控制机上：

```bash
cp deploy/gpu/remote.example.yaml deploy/gpu/remote.local.yaml
chmod 600 deploy/gpu/remote.local.yaml
```

填写 GPU 服务器的 SSH 地址、端口、用户、鉴权、容器运行时和 DCGM 镜像，然后：

```bash
uv run --group gpu-deploy python deploy/gpu/remote.py \
  deploy/gpu/remote.local.yaml
```

首次连接必须核对主机指纹。密码不应出现在 shell 命令、Run YAML 或 Git 中。

### 8.3 独立 CUDA 诊断

CUDA kernel 分析使用 `nsys` 在独立诊断窗口采集，随后用 Nsight Systems 查看原始 `.nsys-rep`。工作台没有 Nsight 分类，也不把摘要导入 Loki。正式性能验收使用工作台中的已提交指标。实时远程 GPU 观测是 DCGM。

配置 DCGM 之前，请阅读 [GPU 操作细节](../deploy/gpu/README.md)。

## 9. 日常操作清单

### 每次 Run 之前

- 确认数据格式与 Normalization Plugin 匹配；
- 确认 tokenizer 与目标模型匹配；
- 从 Benchmark 实际所在的主机/容器检查 `base_url` 可达；
- 使用新的 SQLite 路径和日志名；
- 确认请求的 `max_tokens`、并发/速率、停止条件和 SLO；
- 确认 API Key 只通过环境变量传入；
- 要求精确归属服务指标时，确保被测模型实例没有其他流量。

### 运行中

- 不要删除、移动或单独复制 SQLite/WAL；
- 不要用 `kill -9` 或停容器代替 Ctrl-C 正常取消；
- 查询页面与 Observation 会消耗机器资源；若打开了 Observation，正式验收需在相同负载下做开/关对照。验收数字仍取 SQLite / 工作台，不用 Grafana 面板分位数做门禁；
- 运行中页面只显示已提交事实，未完成请求不应被当成终态。

### Run 结束后

- 记录 Run ID、配置副本、数据版本、tokenizer/模型版本和 SQLite 路径；
- 核对 Run/Trial 终态、失败/取消数、SLO 证据和 unavailable reason；
- 等 writer 关闭后再备份 SQLite 目录；
- 不把 Mock、诊断 Run 或共享服务的聚合数据宣称为正式模型性能。

## 10. 常见问题

### 配置报 unknown setting

大多数 Plugin 会拒绝未知字段。查 [全参数说明](../examples/config-reference.yaml)，并确认字段放在正确 Stage 的 `settings` 下。

### 为什么配置了 `targets.engines` 却没有发请求

`targets` 只是 Observation 抓取关联。真正的 HTTP 请求地址是 `pipeline.executor.settings.base_url`。

### Grafana 打不开，或 P99 和工作台不一样

官方 P50 / P90 / P95 / P99 在 SQLite，任务中心 `http://127.0.0.1:8088/#/runs` 经 ResultReader 显示。默认首页 `#/dashboard` 不展示这些分位数；Stage 示意图是流程说明，不是实测结果。Grafana 面板分位数是 Prometheus `histogram_quantile` 估算，可以和 SQLite 不一致。禁止用面板分位数或首页示意图做验收或门禁。

没有 Docker、诊断端口冲突、没装 `observation` extra，或采集器 / OTLP 不可达，都不否定已经写入 SQLite 的官方结果。缺诊断不是压测失败。`/grafana/` 空白只说明可选诊断没起来。minimal 已启动时 `/grafana/` 应能打开；日志和 Profile 面板显示缺失时，需要 `bash deploy/observation/deploy.sh up full`，不是把缺失记成零。未配置 `grafana_url` 时工作台不挂载诊断 iframe。身份跳转参数见 [6.1](#61-工作台到-grafana-的身份跳转)。详见 [5. 查看结果](#5-查看结果)。

### 为什么 Trace 为空

确认 `observation.enabled: true`、`trace_mode: observe` 或 `debug`、`trace_export: true`、OTLP 地址可达；observe 请求还需被 `sample_rate` 选中。共享服务没有服务端埋点时，客户端 `traceparent` 也不会自动产生引擎内部 Span。

### 为什么 TTFT/TPOT 不可用

非流式响应不会用零值伪造 TTFT/TPOT/ITL。文本 token usage 缺失、非文本输出或样本条件不足时，也会保留明确的 unavailable reason。

### 这些延迟和 vLLM / SGLang 是同一个数吗

名称相同不够。本项目 TTFT 是请求发出到首个 streamed output。Chat 与 vLLM #62341（`dcf8158cdc`）一样：role + 空 content、空 reasoning、空 tool_calls、空 delta、usage、finish、ping 和 `[DONE]` 不开始 TTFT，也不产生 ITL；`content` 为 `""` 且没有 `role` 的 token 仍算一次输出。PyPI `vllm==0.32.0` 和 vLLM 仓内 `rust/src/bench`（止于 2026-10-06，未跟随这条）仍把这些 content-free 帧算进 TTFT/ITL。本仓库 Rust Chat 执行器已对齐；没有第二套 Python SSE 计数。ITL 是相邻输出事件的接收间隔；
TPOT 是 `(最后输出事件 − 首个输出事件) / (completion_tokens − 1)`，分子不含随后的 usage 或
`[DONE]`。vLLM bench serve 与 SGLang bench_serving 把 TPOT 写成 `(latency − TTFT) / (output_tokens − 1)`，
但两者的 `latency` 结束点不同。非流式不会把 TTFT 设成总延迟。公式、单位和仍然保留的差异见
[服务压测指标对照](serving-benchmark-metrics.md)。

### 为什么稳态窗口和全窗口不一样

全窗口 `overall` 覆盖整个 Trial。稳态窗口 `steady_occupancy` 只保留占用达到阈值的最长连续时段。
使用 `scheduler.load: {ramp_up_s: 60, hold_s: 300}` 可以先爬坡 60 秒，再保持 300 秒；与 stop 互斥。闭环控制活动请求许可，开环控制到达率。报告并列展示 overall、hold 与独立的占用窗口；hold 不完整时保留不可用原因。样本建议不少于 5 倍目标并发，小数据集不足不因此失败。口径、与 AIPerf / AISBench 的差别和检查步骤见
[稳态压力与统计窗口](steady-state-pressure.md)。

### 为什么实际速率低于配置速率

开环速率是目标到达率。数据需求、Session 内串行依赖、服务响应、并发上限、pending 队列和调度滞后都可能使实际速率更低。

### 旧 SQLite 无法打开

当前 schema 为 22，measurement contract 为 `standard-window-v14`。Completions 在合法 choice/text、finish、完整 DONE 和固定 usage 校验通过时，即使零输出也进入成功人口；没有输出事件时不生成 TTFT 等时钟。Responses 在明确 max_output_tokens 且 error:null 时作为预算耗尽成功，并保留原生状态、原因及错误报告标量；空成功人口的 token 均值为 unavailable/no_samples，失败 usage 保留。既有计时公式、负载计划、可靠起点、精确 hold 与客户端流量/首输出边界占用不变。旧数据库（包括 v13）直接拒绝，不提供 migration 或兼容读取。

## 11. 进阶能力索引

只在需要对应能力时打开：

- 全部 Run YAML 字段：[config-reference.yaml](../examples/config-reference.yaml)
- 示例选择：[examples/README.md](../examples/README.md)
- M2 场景包（Chat / LongBench / Embedding+Rerank）：[m2-scenario-packs.md](m2-scenario-packs.md)
- 稳态压力与全窗口 / 稳态窗口：[steady-state-pressure.md](steady-state-pressure.md)
- Sweep 与 SLO：[sweep-slo.md](sweep-slo.md)
- GuideLLM prefetch 与 sweep rampup（`a50aefb994` / `e608371f68`，不是 `guidellm==0.8.1`）：[guidellm-prefetch-rampup.md](guidellm-prefetch-rampup.md)
- AIPerf raw payload 与 system prompt（[#1328](https://github.com/ai-dynamo/aiperf/pull/1328) / `3fc7d4c542`，不是 `aiperf==0.13.0`）：[aiperf-raw-payload-system-prompt.md](aiperf-raw-payload-system-prompt.md)
- 与 vLLM / SGLang 的延迟和 goodput 对照：[serving-benchmark-metrics.md](serving-benchmark-metrics.md)。`run --goodput ttft:<ms> tpot:<ms> e2el:<ms>` 另报 request goodput、output-token goodput 与 per-SLO attainment（GuideLLM #1270，`serving-goodput-v2`）；不传则输出不变，也不改 TTFT / ITL / TPOT / E2E 公式。
- 离线请求分析：[request-analysis.md](request-analysis.md)
- 可选诊断：Grafana Run 页面与查询接口：[run-observation.md](run-observation.md)
- Observation 内部边界：[observation.md](observation.md)
- Docker 运维细节：[deploy/README.md](../deploy/README.md)
- GPU 与 DCGM：[deploy/gpu/README.md](../deploy/gpu/README.md)
- 离线数据集构造示例：[`examples/corpus/`](../examples/corpus/)；string/tokenid、PrefixLen、
  顺序采样命中率与 `block_size` / `dp_size` 见 [离线负载](offline-workloads.md) 的 `tokenid.yaml`、
  `prefix-hit-rate.yaml`、`prefix-hit-rate-blocks.yaml` 与 `run-prefix.yaml`。opt-in 的
  tokenize-prompt 整数 ID 见同文的 `tokenid-tokenize-prompt.yaml` 与 `run-tokenize-prompt.yaml`
- Plugin 开发与执行契约：[plugin-runtime.md](plugin-runtime.md)
- 系统架构：[architecture.md](architecture.md)
- Cobalt 首页（默认路由 `#/dashboard`）与文案：[平台首页](platform-dashboard.md)、[首页内容配置](homepage-content.md)。任务中心、Run 详情和请求页仍是 `#/runs`、`#/runs/<run_id>`、`#/runs/<run_id>/requests`


## 原始回放、业务协议与实验工作台

- 六来源先离线准备、再运行 timeline 或 AgentX causal：见 [生产 Trace](production-traces.md)，示例
  `examples/trace-timeline.yaml`、`examples/trace-causal.yaml`。AgentX 1.0.7 正文准备是
  `examples/agentx-prepare.yaml`；整树持续回放与快照预热是 `examples/agentx-replay.yaml`。
  这两份示例不构成提交认证。客户端发出 marker 或 salt 只说明请求已带上隔离字段，不证明后端缓存隔离已经生效。AgentX 子代理是 SPAWN：
  `parent_correlation_id` 标明直接父分支，sticky 登记在子会话自己的 `correlation_id`。FORK 共享父
  entry；JOIN 只表示父是否等待，不共享 sticky。
- `openai-completions` 使用文本 snapshot，也接受 tokenize-prompt 的整数 `prompt` 数组
  （`first_turn_prefix` 对整数数组直接拒绝，不改写成字符串），并检查固定输出长度；`openai-responses` 使用同名
  Normalization 的原生 input/tools 快照，支持文本和函数事件，但不执行工具或维护服务端会话。
- `openai-embeddings` 配对 embedding Normalization，固定 float 向量；rerank 配对同名 Normalization，
  固定 `/v1/rerank`。只有请求延迟、输入计数和成功率适用；生成时间指标保留 unavailable。
- 质量关联、每 Trial 服务准备、串行实验、跨 Run 回归、Web/Rich TUI 的配置和命令见
  [实验与交互入口](experiments-and-control.md)。


## 七天明细与永久汇总

每次 Run 使用独立的 saver `path`，例如 `results/run-001.sqlite`。正常收尾自动产生相邻的
`run-001.sqlite.archive/summary/` 与 `details/`。封存包含逐行事实核对及永久部分独立解码；
失败保留 SQLite。关闭 Observation 同样完成这些步骤，无需 observation extra、Observer 或外部后端。

```bash
# 到期清理：永久汇总通过验证且没有活跃读者时，删除 SQLite 和 Parquet details
uv run perf-benchmark results cleanup --root /absolute/results

# 重试已结束且 writer 已关闭的未发布归档（也用于崩溃后已确认终态的结果）
uv run perf-benchmark results archive /absolute/results/run-001.sqlite

# 七天后也可独立生成报告；compare 接受 archive 目录
uv run perf-benchmark report /absolute/results/run-001.sqlite.archive --output /tmp/report.html

# 永久正式指标跨 Run 查询：保留 unit/formula/availability，原值不重新计算
uv run perf-benchmark results analyze /absolute/results/run-001.sqlite.archive /absolute/results/run-002.sqlite.archive \
  --sql "SELECT run_id,metric,statistic,value,unit,formula_version,availability FROM metrics WHERE scope='run' AND metric='e2e' AND statistic='p99'"

# 七天内的明细扫描：任一 Run 到期或缺失明细时，整个查询拒绝
uv run perf-benchmark results analyze /absolute/results/run-001.sqlite.archive --details \
  --sql "SELECT run_id,status,count(*) AS requests FROM requests GROUP BY run_id,status"
```

`cleanup` 为显式命令，本轮不自动安装定时任务。运行中、结束时间未知、归档缺失/损坏或租约未释放的明细受到保护。
到期拒绝新下钻，即使文件尚未物理删除；HTTP 返回 410 / `detail_expired`。
summary 的 `runs/trials/trial_facts/metrics/windows/groups` 视图独立于明细；`--details` 增加
`requests/attempts/sessions` 原始事实视图，JSON/字典是已提交编码，关联始终限定 Run。
跨 Run SQL 是显式分析，不将平均 P99 标成合并分位数；正式对比继续使用 `perf-benchmark compare`。


专用结果工作台见[React 工作台](workbench.md)。只读浏览官方结果不需要启用 Observation，也不需要打开 `/grafana/`。同页“监控与排查”只在启动了可选诊断后才有数据。
