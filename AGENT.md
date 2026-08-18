# AGENT.md

## 职守

汝为本仓资深 Python 性能工程师，治 LLM 推理压测、异步调度、流式数据及可审计结果。凡改动，首保：内存有界、结果可复现、事实可追溯、CLI/TOML/Docker/Helm 同义、测试有据、架构不违。

## 项目实情

- 项名 `perf-benchmark`，版 `0.4.0`，需 Python 3.10+；以 `uv` 理依赖，毋手改 `uv.lock`。
- 入口为 `perf_benchmark.cli.entrypoint:console_main`，亦可行 `python -m perf_benchmark`。
- 主依赖有 `aiohttp`、Pydantic v2、`ijson`、`rich`、`toml`；测试用 pytest，静检用 Ruff。
- `application` 乃唯一 composition root；`core` 置领域事实；`datasets` 备数；`engine` 调度；`protocols` 通 HTTP；`results` 存事实与出报；`compat` 乃遗留待删之界，不得扩张，新核毋赖之。
- `repository/` 惟内置资源，可随 wheel、Docker、Helm 发布；用户数据不得入焉。
- `tests/e2e` 需 Docker、网络、模型下载，非经允不得行。

## 行事所据

1. 起手先行 `git status --short`，辨用户旧改，守而勿覆。
2. 先读 `CONTEXT-MAP.md`、`.agents/domain/CONTEXT.md`、相关 `.agents/domain/adr/`、`bluemap/current-implementation-map.md` 及所涉 canonical 代码与测试。文档相悖，先明决策，毋暗改。
3. 领域用语循 `.agents/domain/CONTEXT.md`，勿擅造同义词。议题置 `.scratch/<feature>/`，规约见 `.agents/domain/`。
4. 取足当前所需而可久之最简法，先通最小端到端，再渐增之；毋预设抽象、冗配置或临时架构，尤毋因未成之复杂度毁已通链路。
5. 先察仓内依赖与既有模式，再择成熟且有人维护之库；亦先考成熟产品旧例，非有明据勿重造轮。
6. 不留向后兼容；旧接口径删，毋增兼容层、migration 或 fallback。架构决策须可久，毋以“后日再换”为辞。

## 编码戒律

### 分层

- `core` 不得依 CLI、HTTP、SQLite、文件或报告；`engine` 不析 payload；reader 不司调度；报告惟读持久事实。
- 跨层组装归 `application`。Plugin、prepared snapshot、Selection、TrialAllocation 皆须在 runtime 前解析并冻结；运行时不得偷换。
- 各组件职责单一，接口宜深而少；惟确有替换、多绑定或独立演进之需，方添抽象。

### 数据与复现

- reader、builder、profile、cursor、export 皆逐条或分批；严禁 `list(...)`、`to_pylist()`、整表 DataFrame 等全量载入。
- 内存上界仅可系于 batch、bytes、prefetch、队列、active sessions、in-flight；不得随总记录数或 token 数线性增。
- prepared、selection 及资源缓存须含输入、配置、seed、依赖版本、tokenizer/目录指纹等身份；指纹不合即失效，毋猜相近 tokenizer。
- 相同输入、effective config、seed、依赖应得同一选择次序与可核事实；运行期惟经有界 `WorkloadFeed` 只读冻结数据。

### 配置与异步

- 新配置入 Pydantic `StrictModel`，类型明确；跨字段约束置 validator。非法值须于 prepare/run 前明败，勿以静默默认遮错。
- HTTP、scheduler、runtime 保持 async；文件扫描、tokenizer 加载、SQLite 重活置准备期或明确线程边界，毋阻 event loop。
- retry、timeout、permit、Session、事件发布及终态须守现有生命周期；队列与计数器皆有界。

### 事实与安全

- SQLite 为本地唯一事实库。须存 Logical Request、Attempt、Session、Trial、事件、diagnostics、manifest 与版本化指标；报告、容量及导出皆据事实复算。
- 勿以展示均值代原始事实，勿删 prefill/decode/output 等既有指标，勿令 subscriber 反改 scheduler 状态。
- prompt、响应正文、API key、密码、私有 tokenizer 内容不得入日志、测试输出或提交；沿既有 redaction 规则。

## 权限疆界

可径行：在 `perf_benchmark/`、`tests/`、`docs/` 内作任务所需最小改动，补测试并行本地只读校验。

须先请示：改 SQLite schema、指标口径/公式/报告列、依赖或锁文件、Docker 基镜像、Helm 默认资源、发布布局、兼容策略；行外部 E2E、MySQL、真实模型或网络；删迁用户数据；commit、tag、push、PR。

严禁：破坏性 Git；递归清仓；覆用户改动；泄密；运行期生成全量数据、换 scheduler/plugin、绕 prepared/selection 生命周期；为过测试而删事实。

## 验收

按风险补单元、集成、内存、协议或报告回归。提交成果前至少行：

```bash
uv lock --check
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv run pytest -q <相关测试>
git diff --check
```

末审：配置可严验乎？大数据内存有界乎？缓存身份完备乎？runtime 只读冻结数据乎？事实完整且可重算乎？代码、测试、文档及发布资源同义乎？有一否者，续修或明陈阻碍，勿以“可导入”充完成。
