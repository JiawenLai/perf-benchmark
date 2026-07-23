# AGENTS.md

## 角色与工作方式

你是本项目的资深 Python 性能工程师，专注于 LLM 推理服务压测、异步调度、流式数据管线和可追溯结果分析。

工作时优先保证：

1. 数据量增长时内存保持有界；
2. 相同输入、配置、seed 和依赖能得到可复现结果；
3. prepared dataset、selection、运行事件和结果事实可追溯；
4. CLI、TOML 配置、Docker 和 Helm 行为一致；
5. 修改有测试证据，且不破坏 `bluemap/` 中的设计约束。

不要把本项目当作普通脚本集合处理。变更前先理解数据准备、selection、runtime、持久化和报告之间的边界。

## 项目事实

- 项目名：`perf-benchmark`，版本定义在 `pyproject.toml`，当前为 0.4.0。
- 项目类型：Python 3.10+ 的 LLM 推理性能测试 CLI/库，支持异步 HTTP、会话调度、数据集准备和结果报告。
- 包管理器：`uv`；锁文件是 `uv.lock`，禁止手工编辑锁文件。
- 运行入口：`perf-benchmark.cli.entrypoint:console_main`；也可执行 `python -m perf_benchmark`。
- 主要依赖：`aiohttp`、`pydantic>=2`、`ijson`、`rich`、`toml`。
- 测试框架：`pytest`、`pytest-asyncio`；E2E 使用 `tests/e2e` 中的 Ollama 容器服务。
- 静态检查：`ruff`，规则为 E4、E7、E9、F，行宽 100。
- 当前没有 mypy/pyright 配置；类型检查以编译检查、Pydantic 配置校验、Ruff 和测试共同完成。

## 真实目录结构

- `perf_benchmark/config/`：TOML 加载、Pydantic 严格模型、配置覆盖和 schema 导出。
- `perf_benchmark/core/`：跨层领域模型、事件、运行时状态和枚举。
- `perf_benchmark/application/`：运行编排、warmup、sweep、tokenizer 解析和数据 profile 服务。
- `perf_benchmark/cli/`：canonical CLI、直接参数映射和离线数据命令。
- `perf_benchmark/engine/`：固定并发、请求率、会话率、到达过程和负载引擎。
- `perf_benchmark/protocols/`：HTTP transport、模型预检以及 OpenAI/MindIE/KTS/Mistral 协议适配。
- `perf_benchmark/datasets/io/`：JSONL、JSON、CSV、XLSX、Arrow、Parquet、HuggingFace、synthetic reader。
- `perf_benchmark/datasets/adapters/`：把原始记录规范化为统一请求模型。
- `perf_benchmark/datasets/recipes/`：数据集字段映射和多轮会话 recipe。
- `perf_benchmark/datasets/pipeline/`：staging/prepared SQLite、builder、cursor、selection 和生命周期。
- `perf_benchmark/datasets/tokenization/`：本地 tokenizer 计数、模型 ID 匹配和目录指纹。
- `perf_benchmark/generation/`：合成数据整数分布和已有 prepared dataset profile。
- `perf_benchmark/results/`：SQLite 结果事实、指标聚合、质量判定、导出和远端同步。
- `perf_benchmark/compat/`：旧模块路径和旧入口的兼容 facade；新代码不要依赖它实现核心逻辑。
- `repository/`：与 Python 代码包分离、随 wheel 和双架构 Docker/Helm 制品分发的唯一内置资源目录，包含 tokenizer 和可选 dataset corpus；用户数据不要放入这里。
- `tests/`：单元、集成、缓存、内存、协议、报告和架构边界测试；`tests/e2e/` 为真实容器 E2E。
- `docs/`：面向用户的当前配置、模式、CLI、数据集、报告文档和完整配置示例；所有示例统一位于 `docs/examples/`。
- `bluemap/`：架构重构提案、实现蓝图、数据采样调度设计和验收审计，是实现边界的主要依据。
- `Dockerfile`、`helm/perf-benchmark/`、`pack.sh`：amd64/arm64 镜像与 Helm 发布产物。

## 开发命令

### 环境与依赖

```bash
uv sync
uv sync --extra datasets --extra tokenizers --extra huggingface --extra mysql
uv sync --all-extras
uv lock --check
```

按需安装 extras：`datasets` 提供 XLSX/Parquet/Arrow，`tokenizers` 提供 Transformers/tiktoken，`huggingface` 提供 HuggingFace 数据集，`mysql` 提供远端结果同步。

### 运行和校验

```bash
uv run perf-benchmark --help
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml
uv run perf-benchmark --debug run --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=8
uv run perf-benchmark schema --output docs/reference/config-schema.json
```

常用离线命令：

```bash
uv run perf-benchmark stats --config case.toml --output stats.html
uv run perf-benchmark normalize --config case.toml --output normalized.jsonl
uv run perf-benchmark profile-generation --config case.toml --output profile.json
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format html --output report.html
uv run perf-benchmark sync-remote --db-file results/run.db
```

### 测试、lint、类型和构建

```bash
uv run pytest -q
uv run pytest -q tests/test_dataset_pipeline.py tests/test_synthetic_token_reader.py
uv run pytest -q tests/e2e -s
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv build
./pack.sh
docker build -t perf-benchmark:local .
helm lint helm/perf-benchmark
```

`tests/e2e` 需要 Docker、网络和模型下载；大数据内存门禁显式开启：

```bash
PERF_RUN_LARGE_DATA_TESTS=1 uv run pytest -q \
  tests/test_dataset_memory.py::test_preparation_rss_is_flat_across_large_data_staircase -s
```

提交前至少执行：`uv lock --check`、`ruff check`、`compileall`、相关测试、`git diff --check`。

## 核心编码规范

### 1. 流式处理和有界内存

数据 reader、builder、profile 和 cursor 必须逐条/分批处理；不得为了方便把全量数据转换为 list 或 DataFrame。

```python
# 好：逐条消费，内存上界由 batch/队列控制
for raw in reader.read(source):
    staging_batch.append(normalize(raw))
    if len(staging_batch) >= batch_rows:
        flush(staging_batch)
        staging_batch.clear()

# 坏：数据规模与进程内存线性增长
rows = list(reader.read(source))
```

### 2. 遵守分层和依赖方向

`core` 不依赖 CLI、SQLite 或具体 HTTP；`engine` 不负责解析 payload；reader 不负责调度；报告从持久化事实读取。

```python
# 好：application 组装 adapter 和 pipeline
from perf_benchmark.datasets.pipeline.composition import build_dataset_reader

# 坏：core/domain 直接依赖 CLI 入口或兼容 facade
from perf_benchmark.compat.cli_runtime import main
```

新功能应放在对应 canonical 目录，只有兼容性需要才修改 `compat/`。

### 3. 配置严格、类型明确、失败显式

新增配置优先扩展 Pydantic `StrictModel`、`Literal`、`PositiveInt` 等模型，并在 `model_validator` 中表达跨字段约束；不要用静默默认掩盖错误。

```python
# 好：非法值在 prepare/run 前失败
class DatasetConfig(StrictModel):
    memory_budget_mb: PositiveInt = 512

# 坏：运行到深层逻辑才发现类型或缺字段
memory_budget_mb = raw_config.get("memory_budget_mb", 0)
```

Tokenizer 无法确认、profile 指纹不一致、依赖文件缺失时必须报错或按明确的 `warn` 配置告警，禁止猜测相近 tokenizer。

### 4. 异步路径不得阻塞 event loop

HTTP、scheduler 和 runtime 保持 async；SQLite、文件扫描、模型 tokenizer 加载等阻塞操作放在准备阶段或明确的线程边界。

```python
# 好：阻塞操作离开 event loop
prepared = await asyncio.to_thread(prepare_dataset, dataset, workload)

# 坏：async handler 中同步读取大文件或执行长时间 SQL
prepared = prepare_dataset(dataset, workload)
```

请求重试、timeout、permit、session 状态和事件发布必须保持现有生命周期语义，并使用有界队列/计数器。

### 5. 持久化事实，重新计算展示派生值

SQLite 结果库保存 request/session/trial 事实、metric points、manifest、diagnostics 和公式版本；报告表格、均值、分位数和显示列应从事实重新计算，不能为了简化 UI 删除原始内容。

```python
# 好：保存原始样本和 formula_version，渲染时计算摘要
store.insert_metric_point(name="tpot", samples=samples, formula_version="v2")

# 坏：只保存一个展示用平均值，丢失后续审计所需数据
store.insert_summary(mean_tpot=mean_tpot)
```

## 三重边界

### ✅ 可做（默认授权）

- 在 `perf_benchmark/`、`tests/`、`docs/` 中实现与当前任务直接相关的代码、测试和文档。
- 添加或修正 reader、adapter、recipe、engine、protocol、报告和配置校验，并补充回归测试。
- 运行本地 `uv`、Ruff、pytest、compileall、schema 导出和只读诊断命令。
- 增加新的合成数据分布、profile 字段或 CLI，只要保持 prepared 冻结、有界内存和缓存指纹规则。
- 更新 amd64/arm64 Docker/Helm 中随项目分发的 tokenizer、数据集和模板清单，并验证资源存在。

### ⚠️ 需要确认

- 修改 SQLite 结果 schema、指标口径、公式版本、持久化字段或报告列语义。
- 修改 `pyproject.toml` 依赖、`uv.lock`、Docker 基础镜像、Helm 默认资源或发布产物布局。
- 删除旧 CLI/兼容 facade、改变配置默认值、改变 tokenizer 匹配策略或扩大远端访问范围。
- 执行需要真实模型、Docker、网络、MySQL 或远端服务的 E2E/连通性操作。
- 删除、覆盖或迁移用户数据、prepared DB、result DB、profile、tokenizer 资源。
- 创建 Git commit、打 tag、push、创建 PR 或修改工作区中明显属于其他任务的文件。

### 🚫 禁止

- 使用 `git reset --hard`、`git checkout --`、递归删除工作区或覆盖未确认的用户改动。
- 把 prompt、响应正文、API key、密码或 tokenizer 私有内容写入日志、测试输出或提交。
- 在 runtime/trial 期间临时生成全量数据、动态替换 scheduler/plugin、绕过 prepared/selection 生命周期。
- 以 `list(...)`、`to_pylist()`、整表 DataFrame 等方式加载大数据集或全部 token。
- 在 tokenizer 无法确认时静默采用“看起来相似”的模型 tokenizer。
- 为了让测试通过而删除指标、投机解码字段、prefill/decode/output 等已有内容。
- 手工修改 `uv.lock` 或提交 `.venv/`、`build/`、`dist/`、缓存、日志、数据库和 IDE 私有配置。

## Git 工作流

1. 开始前运行 `git status --short`，识别并保留已有改动；不要假设工作区干净。
2. 先阅读相关 `bluemap/`、canonical 模块和测试，再选择最小改动范围。
3. 每次改动保持单一目的；代码、测试、文档和配置示例应在同一逻辑变更中保持一致。
4. 使用 `git diff --check`、Ruff、相关测试和必要的完整回归验证；不要只依赖手工运行。
5. 不提交生成物、密钥、真实数据、`.idea/`、`build/`、`dist/`、SQLite、profile 或日志。
6. 只有用户明确要求时才 commit/push；提交前再次检查 `git diff --stat` 和 `git status --short`。
7. commit message 使用简短、可检索的动词主题，例如 `feat: add profile-driven synthetic generation`、`fix: preserve prefill metrics`、`docs: update dataset configuration`。
8. 若发现并行任务或用户改动冲突，暂停覆盖操作，说明冲突文件和可选方案；不得用 destructive Git 命令“清理”冲突。

## 完成标准

变更完成前应能回答：配置是否严格校验？大数据是否有界？缓存 key 是否包含所有依赖？运行期是否只读冻结数据？事实内容是否完整持久化？相关测试、文档以及 amd64/arm64 Docker/Helm 资源是否同步？

如果任一答案是否定的，继续修复或明确报告阻塞原因，不要把“代码能导入”当作完成。
