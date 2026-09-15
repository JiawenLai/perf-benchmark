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
    cache: reset-before-each-trial
  preparation:
    adapter: vllm              # vllm 或 sglang
    exclusive: true           # 用户明确声明独占服务
    warmup_requests: 2         # 另有 1 次独立能力探针
    timeout_seconds: 60
    probe:                    # 独立于测量数据；这些 ID 必须适用于目标 tokenizer
      prompt: [100, 101, 102]
      max_tokens: 8
  quality:
    report: quality/report.json
    config: quality/eval-config.yaml
    tool_version: "1.5.0"     # 声明来源工具版本
    metric: accuracy          # 必须在报告 metrics[].name 中唯一匹配
    threshold: 0.8
    direction: higher         # higher 或 lower
    template_id: model-template-v1
```

质量导入只读取已有 EvalScope JSON 报告及评测 YAML/JSON 配置。不使用顶层默认 score，不启动评测进程。
模型、量化、模板和关键生成参数分别核对：明确不同为 fail，缺失为 unverified，匿名合成 trace 为
not_applicable。模板 ID 与工具版本是用户声明，未做模板正文比对或来源内容散列。有效 Trial 参数若
改变了评测身份中的生成参数，Trial 准备事实的 `quality_status` 为 unverified；不能用旧评分背书。
完整质量正文留在外部报告，SQLite 只保存身份、选定指标/分数/门槛和文件位置。

每次 Trial，包括扫描与独立重复，均按以下顺序执行：查询模型能力、独立协议探针、预热、清空缓存、
确认成功。随后 Host 才创建测量执行资源并启动 Trial。准备失败保留已提交结果并停止实验；准备取消
保留 cancelled Trial，不生成请求。准备入口只能读取冻结的有效 Trial 和取消信号，不能修改负载参数。

vLLM 使用 `/v1/models` 和 POST `/reset_prefix_cache`，要求响应 `success: true`。SGLang 使用
POST `/flush_cache`，要求成功状态及确认文本；协议依据 [SGLang HTTP 服务实现](https://github.com/sgl-project/sglang/blob/main/python/sglang/srt/entrypoints/http_server.py)。
不兼容的服务版本直接失败，不进行旧接口回退。Completions 探针校验实测 completion_tokens 与指定
max_tokens 一致；正式请求也校验固定长度。缺少 usage 无法证明遵循，按协议失败保留已有事实。
这些准备动作会清理缓存，只应配置在已声明独占的服务上；不自动部署或停止模型服务。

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
可能含正文或凭据的值，也不把这些条件当作已验证。原始数据内容始终标为“一致性未验证”。

条件不同或未知且未明确允许变化、指标不可用、公式/单位不一致、或所选 Trial 负载无效时，不得形成
回归判定。没有 max_regression_ratio 时仅报告差异。阈值是相对基线绝对值的最大退化比例，direction
指定 higher/lower；零基线的比例不可用。`within_threshold` 只表示未超过给定阈值，不宣称优化成功。
正式比较公式位于 Standard Metrics 的 compare 入口；Console/HTML/Web/TUI 不重算。

## Web / Rich TUI

```bash
uv run perf-benchmark results serve --root results --config-root examples \
  --host 127.0.0.1 --port 8088
uv run perf-benchmark tui --url http://127.0.0.1:8088
```

结果目录和配置目录必须已存在。Web 打开 `http://127.0.0.1:8088/`。未提供 config-root 时，原只读结果
服务继续可用。配置列表仅选择已有 YAML，没有配置向导；实际运行由独立子进程调用同一 CLI，SQLite
和 HTML 自动使用新路径。进程句柄最多保留 8 个；额度满时先移除已退出句柄，全部运行中则拒绝新建。
取消发送 SIGINT，等待正常收尾，不强杀 writer。服务关闭时请求取消自己启动的进程并等待清理。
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
