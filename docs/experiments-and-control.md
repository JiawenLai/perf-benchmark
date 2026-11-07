# 实验、质量关联与交互入口

正式入口仍是 `uv run perf-benchmark run RUN.yaml`。先配置实际模型、端点、本地数据与目标 tokenizer；
每次使用新的 SQLite 路径。八 Stage 不变，应用入口在 Run 配置外侧完成实验组合与具体服务准备。

## Trial 准备与质量关联

Run YAML 可以增加 `application`：

```yaml
application:
  conditions:
    deployment: vllm-model-config-A
    quantization: none
    template: model-template-v1
    cache: salt-requested
    server_version: vllm-0.6.3      # 缺省仍写入，状态 unknown
    launch_args: vllm serve model   # 非空声明为 declared；缺省为 unknown
  preparation:
    adapter: vllm              # vllm 或 sglang
    exclusive: true           # 用户明确声明独占服务
    warmup_requests: 2         # 从已选数据集按 Session/Turn 顺序执行恰好 2 个请求
    timeout_seconds: 60
  quality:
    report: quality/report.json
    config: quality/eval-config.yaml
    tool_version: "1.5.0"     # 声明来源工具版本
    metric: accuracy          # 必须在报告 metrics[].name 中唯一匹配
    threshold: 0.8
    direction: higher         # higher 或 lower
    template_id: model-template-v1
```

`server_version` 和 `launch_args` 与 deployment、cache、quantization、template 同级。非空字符串为
declared；缺省仍出现在条件里，状态为 unknown，不会静默省略。每次 Run 自动写入 `tool_git_sha` 和
`hostname`。`tool_git_sha.value.long` 是对本仓库执行 `git rev-parse HEAD` 的完整 sha，`short` 是其前
12 位十六进制。git 程序不存在时 reason 为 `git_not_installed`，其余失败为 `git_rev_parse_failed`。
`hostname` 来自 `socket.gethostname()`，失败 reason 为 `hostname_unavailable`。这两项失败只记 unknown，
不使 Run 失败。`tokenizer_fingerprint` 在准备完成后由 Coordinator 从 Turn profile 抄入：恰好一个指纹时
value 是该字符串且 status 为 observed；没有指纹或出现多个不同指纹时为 unknown。指纹来源是 Normalization
已经算好的 `ModelTokenizer.fingerprint`（tokenizer 文件、chat template 与 template options 的 sha256），
这里不重新分词，也不改 TTFT、ITL、TPOT。配置了 `tokenizer_path` 时，`tokenizer_version` 只读取
`tokenizer_config.json` 的 `tokenizer_class`。条件值中的 API key、Authorization、PEM 私钥和 URL userinfo
不会进入 evidence，HTML 实验条件段只转写这份 evidence。

质量导入只读取已有 EvalScope JSON 报告及评测 YAML/JSON 配置。不使用顶层默认 score，不启动评测进程。
模型、量化、模板和关键生成参数分别核对：明确不同为 fail，缺失为 unverified，匿名合成 trace 为
not_applicable。模板 ID 与工具版本是用户声明，未做模板正文比对；一般本地 Loader 文件的来源
SHA-256 和固定 Hub commit revision 单独记录在 Run 条件中，不会验证质量报告所用数据集正文。
有效 Trial 参数若
改变了评测身份中的生成参数，Trial 准备事实的 `quality_status` 为 unverified；不能用旧评分背书。
完整质量正文留在外部报告。SQLite 保存身份、选定汇总指标、分数、门槛和文件位置；
可选的逐样本分数另表保存，见下文「同一样本的质量分数与延迟」。

每次 Trial，包括扫描与独立重复，先查询模型能力，再从 Selector 已选的 Session 按顺序执行
`warmup_requests` 个 Turn。多 Turn 保留 recorded/live 上下文，允许在 Session 中途停止；不足指定
Turn 数直接失败。正式 Trial 随后从同一选中数据集开头执行，预热请求不写正式 Attempt/Turn 结果。
必须配置 `executor.settings.cache_isolation: salt` 或 `first_turn_prefix`。
服务准备与正式请求使用不同的缓存作用域，正式每个 cycle 再分域；`salt` 发送顶层字段，
`first_turn_prefix` 在首条有效 user 内容或 completions prompt 前注入 marker。
后者只适用于 Chat、Responses 和 Completions。不主动清空服务缓存，准备失败保留已提交结果并停止实验。

预热使用与正式请求相同的 Executor 协议构造和响应校验，包括 Completions 固定输出长度。
预热成功只证明客户端已发送所选机制，不证明后端缓存已隔离；服务端不支持 salt 字段时直接失败。
准备事实按实际模式记录 `salt_sent_backend_unverified` 或 `first_turn_prefix_sent_backend_unverified`；
发送后失败或取消使用对应的 `*_attempted_backend_unverified`，尚未发送则为 `not_sent`。
marker 会修改实际输入文本，不能据此宣称输入 token 数不变。
未清空的预热缓存仍占服务容量。这些准备动作只应配置在已声明独占的服务上；不自动部署或停止模型服务。

## 同一样本的质量分数与延迟

每个正式 Turn 的 metadata 带有稳定的 `request_id` 和 `sample_id`。两者都等于数据集样本 id
（Normalization 的 `source_session_id`；没有单独来源 id 时用 session id）。GSM8K 使用记录中的
`id`，缺省为 `gsm8k-{序号}`。`source_turn_id` 仍是该样本内部的 Turn id，例如
`gsm8k-1:turn-1`，用来区分同一样本的多次请求。运行期 Turn id 随 Trial 变化，不能用来对齐分数。

同一 Session 的多个 Turn，以及同一数据集样本在不同 Trial 或 cycle 中的重放，共享这个
`request_id`。导入的分数属于整个 Run。Trial 生成参数若改变评测身份，准备事实里的
`quality_status` 仍是 unverified，样本分不会按新参数重算。

在 `application.quality` 里增加可选的 `samples`，指向 JSONL。每个非空行是一个对象：

```json
{"request_id": "gsm8k-1", "sample_id": "gsm8k-1", "metric": "accuracy", "score": 1.0}
```

`request_id` 与 `sample_id` 可以只写一个，写入时复制到另一个。`sample_id` 是 `request_id` 的别名。
`metric` 省略时使用上面选定的指标名。`score` 必须是有限数。未知字段会被拒绝，请求正文、响应和
鉴权信息因此进不了这张表。同一个 `request_id` 加 `metric` 不能重复。

schema 20 增加 `quality_samples(run_id, request_id, sample_id, metric, score)`。逐样本分数只进这张表。
Run evidence 保留汇总，并记录 `sample_count`。`quality_samples` 随永久 summary 封存。Turn 时钟仍在
七天明细里。

`SQLiteResultReader.quality_request_join(run_id)` 用 `request_id` 连接质量行和 perf 行，不按时间戳猜测。
同一行同时给出质量字段和已经保存的正式延迟：`metric` / `score`，以及 Turn 指标里的 `ttft`、`tpot`、`e2e`
（统计项 `value` 和原单位）。这些值是 Metrics 已经写入的结果，查询不再计算 TTFT、ITL 或 TPOT。

下面的 SQL 只负责按 `request_id` 对齐分数和请求时钟。命名延迟由读取方法从 Turn 的已存指标抄出。

```sql
SELECT k.turn_id, s.session_id, t.trial_id,
       q.request_id, q.sample_id, q.metric, q.score, u.status AS turn_status,
       json_extract(u.metadata_json, '$.source_turn_id') AS source_turn_id,
       f.started_ns, f.first_output_ns, f.response_completed_ns
FROM quality_samples q
JOIN trials t ON t.run_id = q.run_id
JOIN sessions s ON s.trial_id = t.trial_id
JOIN turn_keys k ON k.session_key = s.id
JOIN turns u ON u.id = k.id
 AND json_extract(u.metadata_json, '$.request_id') = q.request_id
LEFT JOIN request_facts f ON f.id = u.fact_id
WHERE q.run_id = ?
ORDER BY q.request_id, q.metric, t.ordinal, s.ordinal, u.ordinal, k.turn_id;
```

压测路径导入分数，不跑完整评测套件。EvalScope `eval --collect-perf` 那种「同一次推理同时写分数和延迟」
没有接进本工具的评测入口。明细过期后 summary 里仍有分数，但没有 Turn 就没有 `ttft` / `tpot` / `e2e`。
打开 `*.db.archive` 时，若旁边的 SQLite 文件还在，SummaryReader 会把这个查询转到那份 SQLite。
Observation 和工作台没有新增页面。

### 字段名与 EvalScope 的差别

| 这里 | EvalScope |
| --- | --- |
| `quality_samples.request_id`，Turn metadata 的 `request_id` | perf SQLite `result.request_id`；旧库要从响应里读 id |
| `sample_id`，省略时与 `request_id` 相同 | 评测 `sample_index` 是插入顺序，不是这里的连接键 |
| `metric` + `score`，例如 `accuracy` | 样本分在评测 review / report，不在 perf `result` 表 |
| 已存 Turn 指标 `ttft`，单位秒 | `first_chunk_latency`，单位秒 |
| 已存 Turn 指标 `tpot`，单位毫秒 | `tpot`，单位秒 |
| 已存 Turn 指标 `e2e`，单位秒 | `latency`，单位秒 |
| `started_ns` / `first_output_ns` / `response_completed_ns` | `start_time` / 首 chunk 时间 / `completed_time`，单位秒 |

EvalScope 的 `result` 表还保存请求和响应正文。这里的 SQLite 不保存正文、鉴权头或 SSE chunk。
ITL 没有放进这条连接结果；它的公式和单位保持原样。

## 串行实验与比较

`examples/serial-experiment.yaml` 引用已有 Run YAML。执行：

```bash
uv run perf-benchmark experiment examples/serial-experiment.yaml
```

每次实验在 output 下创建唯一目录，`index.yaml` 只保存配置和新的 SQLite 路径及比较关系。
不复制指标，不维护实验状态数据库。失败后再次执行会创建新目录和 Run，不覆盖旧结果。
工具异常或准备失败立即停止；普通请求失败和 SLO 不达标保留为结果。没有 SQLite 的条目尚未生成
可读取结果，不能被当作成功。跨部署使用不同 Run；同一部署的扫描和重复仍使用 Trial。

也可以独立比较两个结果：

```bash
uv run perf-benchmark compare results/baseline.sqlite results/candidate.sqlite \
  --config examples/comparison.yaml --output results/comparison.html
```

配置显式选择指标、统计项、窗口和允许变化的条件；可指定 baseline_trial/candidate_trial，值为 SQLite
中的完整 Trial ID。未指定则比较 Run 级别正式指标。源数据、筛选、tokenizer、seed、协议、生成参数、
负载与部署/缓存条件分别记录为 observed/declared/unknown。未识别的准备配置字段以名称列出，不保存
可能含正文或凭据的值，也不把这些条件当作已验证。本地文件在 Run 启动前计算内容摘要，固定 Hub
commit revision 记录为来源身份；其余来源标为未知，不借由 `allowed_changes` 消除未知状态。

条件不同且未明确允许变化、条件未知、指标不可用、公式/单位不一致、或所选 Trial 负载无效时，不得形成
回归判定。没有 max_regression_ratio 时仅报告差异。阈值是相对基线绝对值的最大退化比例，direction
指定 higher/lower；零基线的比例不可用。`within_threshold` 只表示未超过给定阈值，不宣称优化成功。
正式比较公式位于 Standard Metrics 的 compare 入口；Console/HTML/Web/TUI 不重算。

## Web / Rich TUI

专用 React 工作台的构建、页面、只读/控制模式和 Grafana 导航见[工作台说明](workbench.md)。打开 `http://127.0.0.1:8088/` 默认进入 Cobalt `#/dashboard`。官方指标来自 ResultReader，入口仍是任务中心 `http://127.0.0.1:8088/#/runs`。首页 Stage 示意图是流程说明，不是实测结果。Grafana 导航是可选诊断；面板 `histogram_quantile` 分位数不作为验收或门禁。源码启动先构建前端。标准 Docker 镜像在构建阶段带上静态资源。本里程碑不提供 pip、wheel 或 deb。

```bash
uv run perf-benchmark results serve --root results --config-root examples \
  --host 127.0.0.1 --port 8088
uv run perf-benchmark tui --url http://127.0.0.1:8088
```

工作台中的 `status`、`validity`、`metrics`、`coverage`、`evidence` 和分页 `requests`
分别查看运行状态、负载资格、正式指标、观察覆盖、实验条件和已提交请求；`compare` 展示条件差异、
重复资格与判定。操作界面只读取 HTTP/ResultReader 投影，关闭界面不取消 Run。

结果目录和配置目录必须已存在。Web 打开 `http://127.0.0.1:8088/`，默认进入 `#/dashboard`；官方结果列表是 `http://127.0.0.1:8088/#/runs`。带 `--config-root` 时从 `http://127.0.0.1:8088/#/control` 选择已有 YAML 并启动，也可以把一份 YAML 导入配置目录根；导入不启动测试。未提供 config-root 时，原只读结果
服务继续可用，`#/control` 明示只读、不提供启动。标准 Docker results 服务不传 config-root，不能从网页开跑；显式 `bash deploy/benchmark/deploy.sh up web-start` 才给 results 加上 `--config-root /work/config` 和可写结果根。配置列表仅选择已有 YAML，没有配置向导；实际运行由独立子进程调用同一 CLI，SQLite
和 HTML 自动使用新路径。进程句柄最多保留 8 个；额度满时先移除已退出句柄，全部运行中则拒绝新建。
「启动请求已受理」只表示启动请求已被接受。留在启动页且不更换配置、不离开时，可读的 `run_id` 出现后进入该任务；更换配置、离开或准备失败不自动跳转，也不自动重试。
取消发送 SIGINT，等待正常收尾，不强杀 writer；「取消请求已提交」只表示取消已提交。服务关闭时请求取消自己启动的进程并等待清理。
服务重启只重建 SQLite 目录索引，不凭旧 PID 接管进程。进程退出状态与正式 Run 状态分开显示。

请求和分支按 Session ID 查询，默认每页 50 条，返回总数和 offset；服务最大页大小为 1,000。
Web 提供前后翻页与请求详情，TUI 的 `requests <Run> <offset> <Session>` 使用同一 API。
比较、质量、准备、容量有效性和图覆盖来自 ResultReader。控制 POST 要求 JSON 且拒绝跨 Origin。

## 验收边界

本地 HTTP fixture 验证传输、取消、协议、SQL 和展示契约，不等于真实 vLLM/SGLang 性能验收。
真实数据、GPU 服务、TLS/连接复用及 CPU/RSS/收流尾延迟矩阵需要对应环境。启动通知开销可用
`benchmarks/client_saturation.py --start-notifications` 与相同参数关闭通知的结果做三次对照；该开关
只属于基准程序，不增加生产配置或正式统计字段。

## 三种业务协议示例

仓库提供 `examples/openai-responses.yaml`、`examples/openai-embeddings.yaml` 和
`examples/rerank.yaml`，分别配套 `examples/data/` 中的小型输入。先将 YAML 中的
`base_url`、`model` 与 `tokenizer_path` 设置为实际部署，再执行：

```bash
uv run perf-benchmark run examples/openai-embeddings.yaml
uv run perf-benchmark run examples/rerank.yaml
uv run perf-benchmark run examples/openai-responses.yaml
```

每个例子使用独立 SQLite 与 HTML 路径；重跑时指定新的结果路径。
这些例子不自动部署模型。Embedding 和 Rerank 的生成 token 时序指标不可用；
Responses 工具事件仅解析、计数并影响输出类型判定，不执行工具。

## 显式真实 serving 验收

已有 Ollama 测试不替代 vLLM/SGLang 验收。为已下载的数据和目标 tokenizer 配置真实 Run YAML，
包含本章的 `application.preparation`（`adapter: vllm` 或 `sglang`，`exclusive: true`）。
确认服务确实可供本次独占后执行：

```bash
PERF_BENCHMARK_REAL_E2E=1 \
PERF_BENCHMARK_SERVING_E2E_CONFIG=/absolute/path/to/serving-run.yaml \
uv run pytest -q tests/e2e/test_real_serving.py
```

此测试通过应用入口运行原 YAML，验证每个 Trial 的准备事实、工具执行状态、SQLite 计数和分页。
测试输出保存到 pytest 临时目录，不覆盖 YAML 原来的结果文件。请求或 SLO 失败仍保留为测量结果，
测试通过不表示该负载满足 SLO，也不替代 TLS、连接复用和多负载客户端开销矩阵。
没有显式服务配置时保持 skipped，不启动 mock 或自动部署服务。
