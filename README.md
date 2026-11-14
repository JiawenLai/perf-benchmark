# perf-benchmark

perf-benchmark 是以工具本身高性能、测试结果准确、Stage Plugin + Hook 扩展能力为目标的
LLM 性能测试工具。当前提供压测执行、离线负载构造和结果比较，并通过阶段插件、Hook 与
应用层逐步扩展数据集、压测模型、协议、统计指标、可观测性、报告及 Web/TUI。

基准实验的原始日志、SQLite / Parquet 和工具原生报告保留在本地，不纳入版本库；Git 仅保存复现代码、研究文档和精简结果摘要。

[Windows SGLang / vLLM 验证摘要](docs/windows-serving-validation-2026-11-02.md)记录七工具对照、Normalization 与缓存隔离验证、修复范围及尚未完成的验收。

## 第一次使用

**从 [部署、使用与操作手册](docs/user-guide.md) 开始。** 它是新用户的唯一主入口，包含本地 Mock 首跑、真实模型接入、Run YAML、SQLite 官方结果与工作台、可选 Grafana 诊断、Docker、GPU 诊断和常见故障。

对内日常使用有两条路径，见手册[对内分发](docs/user-guide.md#对内分发)。**Path A** 是源码 + uv。**Path B** 是 `deploy/benchmark` 本地 build/up。两者都先准备固定版本的[共享总首页构建输入](docs/benchmark-hub.md)。离线交付使用同批次 wheelhouse；不发布公共 PyPI 包或 deb。

[React 工作台](docs/workbench.md)经 ResultReader 提供 Run、请求明细、曲线和比较。官方数字和验收数字看任务中心 `http://127.0.0.1:8088/#/runs`。任务页的「监控与排查」先显示推理服务、GPU（DCGM）和工具自身的原生趋势；日志、CPU 分析以及展开后的完整看板才使用可选的 `/grafana/`。平台不提供 Nsight 采集、摘要导入或 Nsight 面板。这些诊断不是官方结果入口。

默认首页为 `http://127.0.0.1:8088/#/dashboard`，提供开始测试、任务中心和八 Stage 职责流水线。流水线示意图是流程说明，不是实测结果。[首页文案与流动名词](docs/homepage-content.md)统一由 `frontend/src/platform/homepage.config.json` 配置。

工作台的 `/benchmarks` 可以选择 Perf 或 Eval。Compose 的
`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`，浏览器跳转地址
`EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`。本机安装依赖并构建工作台后，
`scripts/start-workbench.sh` 默认通过 `http://127.0.0.1:5001/` 连接 Eval。

[同页动态端到端验证](docs/single-page-workbench-e2e-2026-10-13.md)记录 2026-10-13 的页面启动、刷新、比较、取消与客户端 Trace。当前从零路径以本节和用户手册为准。

**Path A** 的最短本机自检：

```bash
uv sync --extra observation
uv run python -c "from perf_benchmark import _native; assert _native.now() > 0"
bash scripts/smoke-first-run.sh
```

`uv sync` 在仓库根目录构建 Rust 扩展，并按根目录 `rust-toolchain.toml` 使用 Rust 1.87.0。Mock 首跑使用已提交的 tokenizer fixture，不需要下载模型 tokenizer。脚本要求最后一行 JSON 的 `status` 为 `succeeded`。

**Path B** 在本机构建并启动 `deploy/benchmark`。需要 Engine 与 Compose v2；宿主机不必安装 Python、uv 或 Rust。运行列表不依赖 Observation：

```bash
cp deploy/.env.example deploy/.env
bash deploy/benchmark/deploy.sh up
bash deploy/benchmark/deploy.sh smoke
```

`up` 用 `uname -m` 选择 `linux/arm64` 或 `linux/amd64`，并覆盖本次命令的 `DOCKER_DEFAULT_PLATFORM`。linux/arm64 使用 Rust `target-cpu=generic`。构建结束时核对 `perf_benchmark._native` 的 ELF 与容器架构一致。aarch64 上只有 `sve-probe` 的 `cntb` 失败才设置 `OPENSSL_armcap=0`，请求计时不使用该库。`smoke` 把 LongBench mock 写到 `/work/results`。打开 `http://127.0.0.1:8088/` 默认进入 `#/dashboard`。任务中心 `http://127.0.0.1:8088/#/runs` 的列表中应有 `02-sweep-single-longbench`。这条路径不启动 Observation。容器里直接跑场景脚本会写到 `examples/scenarios/debug/`，页面列表仍为空。验收数字在 `#/runs`，不在 `/grafana/`，也不在 `#/dashboard` 的流程示意图上。需要同页诊断时再执行 `bash deploy/observation/deploy.sh up`（minimal：Grafana、Prometheus、Tempo、Alloy）。日志和 Profile 用 `up full`。细节见手册[第 7 节](docs/user-guide.md#7-完整-docker-部署)。

同一入口的 `/benchmarks` 可以选择 Perf 或 Eval。Eval 浏览器地址
`EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`；Compose 探测地址
`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`。

连接真实 OpenAI-compatible 服务时，从 [最小模板](examples/quickstart-openai.yaml) 开始。[示例导航](examples/README.md) 说明每份示例的用途；[config-reference.yaml](examples/config-reference.yaml) 是全参数字典，不是建议直接复制的日常配置。

## 架构概览

压测内核固定执行一条八阶段流水线：

    loader -> normalization -> selector -> PreparedCorpus
                                          -> scheduler -> executor/runtime
                                                       -> metrics -> saver -> exporter

领域对象只有 `Run -> Trial -> Session -> Turn`。每个 Stage 由公共 Host 与可替换 Plugin 组成：
Host 固定生命周期、测量、资源和数据不变量，Plugin 只实现该阶段的变化策略。Lifecycle Hook
只在稳定生命周期点观察或有限拦截；全局 logging 是固定内核模块，不注册为 Hook。

可选 [Observation](docs/observation.md) 使用独立进程读取 SQLite 已提交结果，提供运行中指标预览、
采样客户端 Attempt Trace 和跨进程资源诊断。安装 `uv sync --extra observation` 后，
在 Run 顶层配置 `observation: {enabled: true}`；[跨设备部署方案](deploy/README.md) 使用
Alloy / Prometheus / Tempo / Loki / Pyroscope / Grafana，支持 Run YAML 指定模型、GPU、Profile 目标及并发 Run 自动发现。
[Run 统一观测](docs/run-observation.md)描述可选的 Grafana 诊断页、统一时间轴和请求分页；官方 Run 列表在工作台 `#/runs`。请求 Trace 默认关闭，可显式开启。
服务端 Span 接入留待后续。关闭 Observation 时不加载可选 SDK，指标与正文计时口径保持不变。Prometheus `histogram_quantile` 只是诊断估算，不能当作验收门禁。缺少 Docker、诊断端口、`observation` extra 或可达的采集器 / OTLP，都不否定已经提交的 SQLite 官方结果。

## Builtin Plugin

离线负载构造使用独立的 `dataset stats`、`dataset generate` 和 `dataset compare` 命令，
支持 random/seed/profile 及 AISBench 风格的 string/tokenid 合成、完整 chat template 计数、固定工具历史和 SQLite
性能对照。它不增加压测 Stage。配置与可执行示例位于 [`examples/corpus/`](examples/corpus/)。
`dataset generate` 的完整生成包按配置、tokenizer 和本地来源复用系统缓存；细节见
[`docs/offline-workloads.md`](docs/offline-workloads.md)。

本次请求目标用 `requested_output_tokens`，缺省时要求显式的
`executor.settings.max_tokens`；不再将历史参考输出长度自动作为请求目标。
预构造数据可选择 `all` Selector，保留完整 Session 和轮次顺序。

Normalization 当前显式注册：

    openqa, gsm8k, openai-messages, longbench_v1,
    sharegpt, longalpaca, embedding, rerank

典型 chat 流程：

    hf-datasets -> gsm8k/sharegpt/openqa -> token-length -> openai-chat
      -> closed-loop -> standard -> sqlite -> console

一个 Stage 只配置一个 Plugin。文本、CSV、JSON/JSONL、Parquet 和 Arrow 统一由
`hf-datasets` prepare 为持久化 Arrow cache，再按 loader `batch_rows` 逐批读取。
Normalization 将正文顺序追加到临时 BlobStore，只把 offset/length 和轻量 metadata 交给
Selector；Selector 完成排序、过滤、limit 和最终 ordinal。Excel 不属于支持格式。

Canonical Turn 使用由 Plugin 约定的非空 `input_kind`（现有 normalization 输出 chat、embedding、rerank）和
`context_mode=snapshot|recorded|live` 描述执行语义。`snapshot` 的 ref 是完整请求输入；
`recorded` 使用数据集 assistant 回复续接；`live` 使用上一轮实测回复续接。ShareGPT 默认只跑
第一组问答，显式启用 `multi_turn` 后才运行完整对话；`live_continuation` 还要求
`multi_turn=true`。`openai-messages` 只做完整 snapshot 回放，不支持 live continuation。
在 normalization 时优先复用 dataset 中的 `usage`、顶层 token 字段和 message
`token_count`；只有缺失部分才批量调用 tokenizer。Normalization 和离线工具共用
`core/tokenization.py` 的 Transformers 实现；`normalization.settings.tokenizer_path` 指向
本地 tokenizer **目录**（例如 `repository/tokenizer/qwen3-5`），不接受单个 JSON 文件。
文本计数不要求 chat template；离线完整聊天计数必须应用目标模型模板。

模型 tokenizer 和外部语料须自行准备，Git 中仅保留[资源说明](repository/README.md)和
[历史本地副本校验清单](repository/resources.sha256)。历史快照的来源与 revision 尚未核实；
清单可核对副本是否一致，运行前仍需确认 tokenizer 与被测模型匹配。

Selector 还提供 `created-turns`：按 `(created_at, source_order)` 精确选择 N 个 Turn，要求每个
入选 Session 都是从首轮开始的前缀。Comparison/repetition Trial 重放同一个 PreparedCorpus，不会重新加载、
normalization 或复制正文。

`embedding`、`rerank` 当前提供正式 normalization；执行端的 HTTP JSON、multipart、binary 和
Duplex 扩展已由最小协议适配器契约测试覆盖，正式执行插件目前仍为 `openai-chat`。
Plugin 责任、Hook 边界与重试/取消语义见 [架构说明](docs/architecture.md) 和
[Plugin runtime 契约](docs/plugin-runtime.md)。

配置顶层 `seed: 42` 是工具随机行为的唯一种子入口，省略时为 `0`，只接受整数（拒绝 bool）。
它控制开环到达、重试、取消及取消阈值、统计 bootstrap、Trace 采样和离线数据生成；
Run 的 metadata 会记录实际 seed。各 Stage settings 不再单独配置 seed。
相同输入与 seed 可以复现随机选择；服务响应和实际运行时序仍受被测系统影响。
Run/数据库唯一 ID 和缓存隔离密钥继续独立生成，不受 seed 控制。

Scheduler 的 `retry`、`cancel` 可分别选择 `model: constant` 固定概率模型，配置独立的
`probability`，统一使用配置顶层 `seed`。成功后重发使用 `retry.on_status: [succeeded]`，取消的
`after_outputs` 支持固定值或 `{min: 3, max: 20}` 均匀整数范围。无需修改数据集，
参见 [概率重发与取消示例](examples/openqa-probability.yaml)。开环 `prefetch` 与 GuideLLM
sweep rampup 见 [GuideLLM prefetch 与 rampup](docs/guidellm-prefetch-rampup.md)；Chat
`system_prompt` 见 [AIPerf raw payload 与 system prompt](docs/aiperf-raw-payload-system-prompt.md)。

Executor settings 配置 model、stream、max_tokens；`extra_headers` 和 `extra_body` 增量添加请求头与 JSON 顶层字段，
与生成字段冲突时报错。[完整示例](examples/openqa-non-stream.yaml)使用 `request-parameters` Hook，在 `trial.before_start`
覆盖该 Trial 的可扩展请求参数；非流式由 Executor `stream: false` 配置。逐 Turn / Attempt 的动态请求由 Executor Plugin 构造。
`run.before_start` 支持 inline 修改 name、metadata；`trial.before_start` 还允许修改
request_parameters，并发与重试仍由 Scheduler 管理。其余事件通过后台 Hook 观察不可变快照。

本地结构化文件默认由 Hugging Face Datasets 在 benchmark 开始前完成解析和 Arrow cache
构建。第二次读取相同文件和 loader settings 时复用 HF cache；本地文件 prepare 不联网。
同一设备的不同 Run 还会自动复用准备缓存：数据源、Loader/Normalization/Selector 配置、seed、
tokenizer 资产及实现未变化时，直接读取已选 metadata 并以只读 mmap 打开正文，跳过逐条读取、
规范化、tokenizer 初始化和选择。命中情况记录在 Run metadata 的 `preparation_cache.hit`。
源数据身份仍通过 Loader 打开后取得，不会缓存实际请求结果或服务端指标。
缓存目录为系统用户缓存下的 `perf-benchmark/prepared/v1`，不随 Run 结束删除；详见
[跨 Run 准备缓存](docs/prepared-input-cache.md)。
Loader 可以指定唯一的缓存目录：

```yaml
pipeline:
  loader:
    plugin: hf-datasets
    settings:
      cache_dir: /data/perf-benchmark-cache
```

`cache_dir` 相对路径按配置文件目录解析；未配置时使用系统用户缓存目录下的
`perf-benchmark/datasets`。缓存始终启用，不提供容量、LRU 或运行中清理接口。停止 benchmark
后可以直接删除该目录。Hub 数据遵守 `HF_HUB_OFFLINE=1`，离线未命中时立即失败。

## 新增 Stage Plugin

在 `perf_benchmark/plugins/<stage>/<plugin>/` 实现该 Stage 的接口，并使用装饰器登记。
八个接口分别位于 `perf_benchmark/pipeline/contracts/<stage>.py`，并统一从
`perf_benchmark.pipeline.contracts` 正式导出。每个 Plugin 必须提供严格 settings parser；
parser 拒绝未知字段并返回已解析值，Registry 冻结该值后将其传给类构造器或 factory。
例如，一个只导出 Run 名称的 Exporter：

```python
import asyncio
from dataclasses import dataclass

from perf_benchmark.plugins import register_plugin
from perf_benchmark.pipeline.context import ExporterContext
from perf_benchmark.pipeline.contracts import (
    ExportOutput,
    ExportResult,
    ResultReader,
)


@dataclass(frozen=True, slots=True)
class RunNameSettings:
    prefix: str = ""


def parse_settings(raw: dict[str, object]) -> RunNameSettings:
    unknown = set(raw) - {"prefix"}
    if unknown:
        raise ValueError(f"unknown run-name setting: {sorted(unknown)[0]}")
    prefix = raw.get("prefix", "")
    if not isinstance(prefix, str):
        raise TypeError("prefix must be text")
    return RunNameSettings(prefix)


@register_plugin(
    stage="exporter",
    name="run-name",
    description="Print the completed Run name",
    settings_parser=parse_settings,
)
class RunNameExporter:
    def __init__(self, settings: RunNameSettings) -> None:
        self.settings = settings

    async def export(
        self,
        run_id: str,
        results: ResultReader,
        ctx: ExporterContext,
    ) -> ExportResult:
        summary = await asyncio.to_thread(results.summary, run_id)
        await asyncio.to_thread(print, f"{self.settings.prefix}{summary['name']}")
        return ExportResult(
            (ExportOutput(kind="stream", location="stdout", format="text"),)
        )
```

在 `perf_benchmark/plugins/__init__.py` 的 `create_registry()` 中显式导入新模块，然后在
配置中将 `run-name` 放入 `pipeline.exporter.plugins` 附加导出列表；`console` 由
Exporter Host 固定先执行，不得被替换或重复配置。其余七个 Stage 仍须配置。显式 catalog
是唯一可用实现目录；没有自动扫描、entry point、class path 或第二套 Args registry。

装饰器只登记包含 `settings_parser + factory` 的不可变 `PluginSpec`，不创建实例。
`create_registry()` 返回独立的目录副本；Coordinator 先解析并冻结七个单选 Stage、
必选 console 和所有附加 Exporter，再创建 binding，之后才创建 Run、Hook 或外部资源。未选中的实现仍会导入，
但不会启动其运行资源。完整规则见
[Plugin 注册与配置选择](docs/architecture.md#plugin-注册与配置选择)。

同一公开契约下新增仓内实现，只应修改插件目录、catalog 的一行显式导入、插件测试和可选示例。
只有领域事实、生命周期状态机，或测量公式、单位、时间点、窗口发生变化时，才允许形成
contracts → runtime → metrics → schema/reader 的受控纵向改动。

## 安装与测试

五个 HTTP 协议通过 PyO3 调用进程内 Rust 扩展。日常使用是上文的 Path A（源码 + uv）和 Path B（`deploy/benchmark` 本地 build/up）。源码路径使用 Rust 1.87.0 和 maturin 在仓库根目录构建 release 扩展，Trial prepare 不再编译。总首页共享包与离线 wheelhouse 的准备见 [共用总首页打包](docs/benchmark-hub.md)。
支持目标和原生验收范围见 [执行契约](docs/plugin-runtime.md#rust-http-执行)。

    uv sync
    uv run pyrefly check --min-severity warn
    uv run pytest -q

默认 `uv run pytest` 和 `uv run pytest -q` 的 `addopts` 含 `-m 'not slow'`，会 deselect 分钟级 `@pytest.mark.slow`。
`dataset.tool_content` 的 AC7b/c 性能门禁用下面的命令跑。脚本收窄到 `tests/pipeline/test_tool_content_perf.py`，并加上 `-s`，方便把测量行贴进 PR：

    uv run pytest -m slow -q

    bash scripts/run-tool-content-slow.sh

slow 用例：

- `tests/pipeline/test_tool_content_perf.py::test_text_preparation_stays_within_budget`（AC7b，text 相对 send 的准备耗时与内存）
- `tests/pipeline/test_tool_content_perf.py::test_client_send_rate_text_matches_send`（AC7c，text 相对 send 的 succeeded-only `workload_rps`）

`test_default_send_preparation_never_converts` 在默认套件里检查 `tool_content=send` 准备路径 `conversions == 0`。
改动 tool_content 热路径、准备路径或 AC7 相关测试的 PR，贴上 `pytest -m slow` 或该脚本的输出。未改这些路径的 PR 不必跑 slow。这里不新增 GitHub Actions slow job。
AC7d（head `tool_content=send` 相对 tip base）的 rate 口径、intra-mode CV 条件门禁和 succeeded-only 规则写在 `tests/pipeline/test_tool_content_perf.py` 模块说明里。

Responses reasoning 离线冒烟对齐 [vLLM #59489](https://github.com/vllm-project/vllm/pull/59489)：把 `examples/protocol/samples/responses-reasoning-stream.json` 按 SSE 送进 Rust `openai-responses` decoder（reasoning / content 样本、completed usage、缺终态则 `Incomplete`）。事件表与命令见 [协议样本说明](examples/protocol/README.md)。不改 TTFT / ITL / TPOT / E2E 公式。`uv run pytest` 会跑 `tests/executor/test_responses_reasoning_smoke.py`。

默认 E2E 读取 `examples/openqa-ollama.yaml`，但替换为临时 OpenQA 数据、测试 tokenizer、mock
OpenAI SSE 服务和临时 SQLite，因此不要求本地模型服务。

真实 Ollama E2E：

    PERF_BENCHMARK_REAL_E2E=1 uv run pytest -m real_e2e tests/e2e/test_openqa.py -s

真实大数据 Loader 验证：

    PERF_BENCHMARK_REAL_DATASET=1 uv run pytest -m real_dataset tests/loader/test_real_datasets.py -s

真实 SWE normalization 性能验收：

    PERF_BENCHMARK_REAL_DATASET_PERFORMANCE=1 uv run pytest -m real_dataset_performance -s

## OpenQA + Ollama OpenAI API

目标服务：

    http://127.0.0.1:11434/v1/chat/completions

运行 10 条 OpenQA、固定并发 2：

    uv run perf-benchmark run examples/openqa-ollama.yaml

GSM8K、ShareGPT recorded 多轮和 SWE/OpenAI message snapshot 的代表性配置分别位于
`examples/gsm8k-openai.yaml`、`examples/sharegpt-recorded-openai.yaml` 和
`examples/swe-openai-messages.yaml`。

开启 Observation 的并发扫描、开环、多轮 SWE 20 分钟和长短连接 7 天配置，
以及无需模型服务的一键 Mock 入口，见 [场景示例](examples/scenarios/README.md)。

结果写入 `examples/debug/results/openqa.db`。SQLite schema 22 / `standard-window-v14` 保存四层状态、
typed Trial facts、各次 Attempt、场景判定、时间和 metric points，
不保存 prompt、response、凭据或生命周期正文。console exporter 只在终端渲染结果表格，
不生成额外结果文件。dataset cache 是可删除的内部缓存，不属于 Run artifact。

完整责任边界见 [docs/architecture.md](docs/architecture.md)。

SLO 多指标扫描和自适应搜索配置见 [Sweep 与 SLO](docs/sweep-slo.md)，支持 `1s`、`50ms`、`1m` 等阈值。
TTFT / ITL / TPOT / goodput 的计时点，以及与 vLLM bench serve、SGLang bench_serving 的差异，见
[服务压测指标对照](docs/serving-benchmark-metrics.md)。Chat 与 Responses 共用输出事件组件位
（content / reasoning / tool / refusal）。Chat 与 vLLM #62341（`dcf8158cdc`）相同：truthy 的
`content`、`reasoning`、`tool_calls`、`function_call`，以及 `content` 为 `""` 且没有 `role` 的
token，各算一次。Responses 的 `reasoning_text.delta` 与 `function_call_arguments.delta` 同样算。
role + 空 content、空 reasoning、空 `tool_calls`、空 delta、usage、finish、ping 和 `[DONE]` 不算。
非空 `reasoning_content` 仍算。PyPI `vllm==0.32.0` 和 vLLM `rust/src/bench`（止于 2026-10-06）
仍把 content-free 的 `choices` 帧算进 TTFT/ITL。TTFT / ITL / TPOT / E2E 的单位和分母未改。
HTTP 200 的 Chat SSE 若带非空 `error`，或扁平 `object` 为 `error`，该请求记为失败，不进入成功数、goodput 或成功请求的 TTFT / completion token 均值。这与 EvalScope [#1887](https://github.com/modelscope/evalscope/pull/1887) / v1.14 一致；`error: null` 不是这条失败。

`perf-benchmark run CONFIG --goodput ttft:<ms> tpot:<ms> e2el:<ms>` 另报 `request_goodput`
（联合达标数 / 窗口时长）、`output_token_goodput`（达标成功请求的服务端 completion token 之和 / 同一窗口）、
联合 `slo_attainment`（达标数 / 可判定数）和已列出键的 `slo_attainment_<key>`
（GuideLLM #1270，`serving-goodput-v2`）。失败计入未达标；取消排除；成功请求缺少某项测量时只退出该项和联合分母。没有取消或缺测时，可判定数才与 SGLang `goodput.py` #43967 的 `sent` 分母相同。键只有 `ttft`、`tpot`、`e2el`，值是毫秒。不传则这些指标不出现，也不改 YAML
`goodput.rules` 的 `goodput_rate` / `goodput_percentage`，也不改 TTFT / ITL / TPOT / E2E 公式。

### 离线请求分析

在 `exporter.plugins` 中追加 `{plugin: html, settings: {output: results/report.html}}` 即可在
保留必选终端表格的同时生成全量报告，
或执行 `uv run perf-benchmark report results/run.db --output results/report.html` 事后重放。
报告包含正式指标、长度/缓存分组、逐请求与 Attempt 下钻及外部证据入口，无需网络或 Trace 采样。
字段口径、配置和受控验证流程见 [请求分析文档](docs/request-analysis.md)。

对外可分享骨架是附加 Exporter `shareable`（Markdown + HTML）。它不替换对内 HTML / console，也不替代 Observation。SLO 单元格保持 `PENDING`。字段和脱敏默认见 [docs/shareable-report.md](docs/shareable-report.md)，可运行示例是 [examples/shareable/export.yaml](examples/shareable/export.yaml)。

生产 Trace 的离线文本准备与 timeline 回放见 [production-traces.md](docs/production-traces.md)，
配置示例为 [trace-timeline.yaml](examples/trace-timeline.yaml) 与
[trace-causal.yaml](examples/trace-causal.yaml)。AgentX 1.0.7 正文准备见
[agentx-prepare.yaml](examples/agentx-prepare.yaml)，整树回放见
[agentx-replay.yaml](examples/agentx-replay.yaml)；这两份示例不构成提交认证。AgentX 子代理是 SPAWN：sticky 登记在自己的
`correlation_id` 上，`parent_correlation_id` 只标明直接父分支。FORK 共享父 entry；JOIN 只表示
父是否等待，不共享 sticky。
综合改进的已实现范围与待办见 [实施状态](docs/improvement-implementation-status.md)；
causal DAG、业务协议、质量关联和 Web/TUI 已实现；真实服务与通知长尾等验收限制见实施状态。

## 参考项目与致谢

perf-benchmark 的负载构造、协议适配、测量口径和验收设计参考了以下开源项目。
感谢这些项目提供可审阅的源码、文档和基准实践。

| 项目 | GitHub 地址 | 具体参考点 |
| --- | --- | --- |
| AISBench | [https://github.com/AISBench/benchmark](https://github.com/AISBench/benchmark) | string/tokenid 合成、长度分布、公共前缀，以及厂商协议和稳态发压口径。 |
| vLLM / bench serve | [https://github.com/vllm-project/vllm](https://github.com/vllm-project/vllm) | Serving benchmark 的请求构造、SSE 事件、服务 token usage、TTFT/TPOT 和 goodput；Responses reasoning 与 Rerank usage 的协议验证样本。Chat streamed output 对齐 #62341（`dcf8158cdc`）。PyPI `vllm==0.32.0` 与 `rust/src/bench`（止于 2026-10-06）仍把 content-free `choices` 帧算作输出。 |
| SGLang / bench_serving | [https://github.com/sgl-project/sglang](https://github.com/sgl-project/sglang) | OpenAI-compatible 请求、流式/非流式行为、速率与并发控制，以及服务指标和缓存状态的对照。`--goodput` 的人口是 GuideLLM #1270（`serving-goodput-v2`）。没有取消或缺测时，可判定分母才与 `benchmark/goodput.py` #43967（`3671503e44`，不在 `sglang==0.5.22`）的 `sent` 相同。 |
| GuideLLM | [https://github.com/vllm-project/guidellm](https://github.com/vllm-project/guidellm) | 数据准备、负载 profile、多轮场景、生产 Trace 回放，以及调度延迟与结果展示的设计对照。prefetch 与 sweep rampup 对齐 #1280（`a50aefb994`）和 #1288（`e608371f68`），不是 `guidellm==0.8.1`。 |
| AIPerf | [https://github.com/ai-dynamo/aiperf](https://github.com/ai-dynamo/aiperf) | 合成分布、端点与输入/输出模态划分、active/effective 统计窗口、HTTP 时序和指标口径展示。AgentX SPAWN sticky 对齐 #1567（`d1f80b6f04`）：子会话用自己的 correlation id，不是 FORK。raw payload 与 system prompt 对齐 #1328（`3fc7d4c542`，不是 `aiperf==0.13.0`）。 |
| EvalScope | [https://github.com/modelscope/evalscope](https://github.com/modelscope/evalscope) | 随机 Embedding/Rerank 负载、请求模板与协议覆盖，以及质量结果的身份关联。Chat HTTP 200 SSE 的非空 `error` 与扁平 `object:"error"` 记为失败，对齐 [#1887](https://github.com/modelscope/evalscope/pull/1887) / v1.14。 |
| vllm-bench | [https://github.com/vllm-project/vllm-bench](https://github.com/vllm-project/vllm-bench) | Rust 压测客户端、到达控制，以及相同负载下的客户端开销校准。复现入口：`uv run python -m benchmarks.client_overhead`。 |

补充对标调研还包括以下项目，用于评估能力差距和完善验收方法：

| 项目 | GitHub 地址 | 调研范围 |
| --- | --- | --- |
| NVIDIA GenAI-Perf / Triton Perf Analyzer | [https://github.com/triton-inference-server/perf_analyzer](https://github.com/triton-inference-server/perf_analyzer) | [GenAI-Perf 源码](https://github.com/triton-inference-server/perf_analyzer/tree/main/genai-perf)、Embedding/Rankings 批输入、warmup、前缀复用和原生服务发压。 |
| inference-perf | [https://github.com/kubernetes-sigs/inference-perf](https://github.com/kubernetes-sigs/inference-perf) | 负载配置、合成数据和受控发压的组织方式。 |
| MLPerf Inference / LoadGen | [https://github.com/mlcommons/inference](https://github.com/mlcommons/inference) | 测试场景、负载资格、延迟约束与性能结果的有效性判定。 |
| k6 | [https://github.com/grafana/k6](https://github.com/grafana/k6) | 通用 HTTP 发压、运行与停止流程、错误统计和结果导航。 |
| Locust | [https://github.com/locustio/locust](https://github.com/locustio/locust) | 用户场景组织、并发控制、失败统计和交互式压测流程。 |

各项参考的源码证据、具体采用范围、已补齐能力与待验收差距见
[六维对标与补齐报告](docs/research/benchmark-six-dimension-gap-plan-2026-10-13.md)；
早期协议、负载与客户端开销对照见
[上游调研记录](docs/benchmark-upstream-refresh-2026-09-28.md)。

指标准确性实测见 [六工具受控 mock 对照报告](docs/research/cross-tool-mock-accuracy-2026-10-13.md)
和 [指标契约及独立复算](docs/research/cross-tool-metric-contracts-2026-10-13.md)。
实验实际运行本工具、EvalScope、vLLM serving benchmark、GuideLLM、AIPerf 和 AISBench，
保留原生报告、正式 SQLite 与服务端发送账本；覆盖流式、非流式、控制帧、尾延迟、失败及 usage 计数。
报告保留工具间未通过的检查，并记录本次发现及修复的 `window_duration` 秒单位错误。

真实服务结果见 [Ollama 六工具 1K/256 实测报告](docs/research/ollama-six-tool-1k-256-2026-10-13.md)，
包含并发 1/2/4/8 的启动命令、逐请求 usage 核验、原生指标差异和保留的失败尝试。
