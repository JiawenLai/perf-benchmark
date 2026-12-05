# React 压测工作台

工作台经 ResultReader 读取已提交的 SQLite 与封存 Parquet。官方数字和验收数字以这里为准，入口是 `http://127.0.0.1:8088/#/runs`。React 页面不重新计算正式统计。`/grafana/` 与 `deploy/observation` 只做可选诊断（服务、GPU、Trace、日志、Profile），不是官方结果入口，也不是默认推荐栈。没有 Docker、诊断端口冲突、缺少 `observation` extra，或采集器 / OTLP 不可达，都不否定已经提交的官方结果；缺诊断不是压测失败。决策说明见[用户手册第 5 节](user-guide.md#5-查看结果)。

矩阵和结果图上的 P50 / P90 / P95 / P99 是 SQLite 正式分位数。Grafana 面板里由 Prometheus `histogram_quantile` 得到的分位数是估算，可以和 SQLite 不一致。禁止把面板分位数当作验收或门禁。

标准 Docker 部署使用 `http://127.0.0.1:8088/`，默认进入 `#/dashboard`；首页左侧提供开始测试、任务中心、结果对比、Docs 和设置，右侧保留动态背景，详见[平台首页](platform-dashboard.md)。任务中心仍可直接访问 `http://127.0.0.1:8088/#/runs`。同一工作台的 `/benchmarks` 可以选择 Perf 或 Eval。Compose 通过共享的 `OBSERVATION_NETWORK` 探测 Eval，`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`。`EVAL_BENCHMARK_PUBLIC_URL` 是浏览器跳转地址，默认为 `http://127.0.0.1:5001/`。本机安装依赖并构建工作台后，可运行 `scripts/start-workbench.sh`，默认通过 `http://127.0.0.1:5001/` 连接 Eval。运行中默认现场，已完成、失败或取消默认结果。任务内左侧是压测现场、测试结果、请求和资源诊断。资源诊断显示推理服务、GPU / NPU 和工具自身的原生趋势，也可打开 Grafana 查看带当前范围的完整看板、日志和 CPU 分析。

工作台和 Docs 的左上角显示返回目的地。功能页可返回首页，直接打开的任务页可返回任务中心；从任务监控进入设置后，可以返回原任务及所选时段。任务和设置使用相同的侧栏选中样式。设置中的「图表」分别控制现场和结果的布局、显示项与统计值，正式结果始终由 ResultReader 提供。

功能页沿用首页的 Cobalt 色板、`p/` 品牌和键帽反馈。任务中心查看、搜索、按状态筛选和刷新，并提供「开始测试」与「对比结果」；没有勾选多个任务的对比栏。对比页搜索、分页选择两个已结束任务作为基准与候选，并支持更换与交换。一侧需要轮次且该任务只有一个轮次时，轮次写入 URL；多个轮次仍要明确选择，显式无效轮次阻止比较，比较本身仍要点「比较结果」。任务详情「任务信息」里的比较入口预选当前任务为基准。任务页左侧切换主功能，右侧显示当前功能的标签和筛选。「返回任务中心」恢复会话中的列表筛选与页码。Docs 在当前服务的 `/docs` 打开兼容数据集目录和使用指南。设置中的图表预览使用实际分页组件；启动页展示当前步骤与所选配置摘要，选择配置不会自动开跑。请求明细收到 404／409／410 时清除已撤销明细和分页；暂时性 503 保留仍可用的缓存事实并显示错误。

功能页使用紧凑的 24px 标题和统一选择器，控件高 40px。设置把布局与显示项集中编辑，旁边展示格位预览和统计值，底栏统一保存；现场与结果的草稿分别保留，切换视图不会自动保存。任务列表压缩为对齐的记录行；对比页将任务和轮次成对排列。请求页直接展示轮次与状态，精确时间、标识及分页条件收在高级筛选，并显示已应用条件数量。

关键结果直接读取所选 Run 或 Trial、所选统计窗口中的 `workload_rps.value` 与
`e2e/ttft/tpot.p99`。不合并 Trial，也不从其他范围借数；未记录和不可用原因保持可见，零值正常显示。
失败使用错误提示，取消使用警示提示，运行中结果标为未最终确定。成功任务的现场流程默认收起，
运行中、失败和取消任务直接展示原始阶段状态；键盘或点击可展开成功任务的阶段事实。正文采用中文无衬线字形，数字与标识保留等宽显示。

## 本地启动

源码开发先构建静态资源：

```bash
cd frontend
npm ci --omit=peer
npm run build
cd ..
uv run perf-benchmark results serve --root /absolute/results \
  --host 127.0.0.1 --port 8088
```

打开 `http://127.0.0.1:8088/#/runs` 浏览结果。只读浏览不需要 config-root 或诊断平台。打开 `http://127.0.0.1:8088/benchmarks` 可以选择 Perf 或 Eval。本机运行 `scripts/start-workbench.sh` 时，`EVAL_BENCHMARK_INTERNAL_URL` 和 `EVAL_BENCHMARK_PUBLIC_URL` 均默认为 `http://127.0.0.1:5001/`。

从源码运行前，先完成本节的 `npm run build`。标准 Docker 镜像在构建阶段包含静态资源，运行镜像不需要 Node，也不从 CDN 加载页面。对内分发支持源码 + uv 和 `deploy/benchmark` 本地 `up`，见[用户手册](user-guide.md#对内分发)。离线安装使用同批次 wheelhouse，见[共用总首页打包](benchmark-hub.md)。公共 PyPI 包和 deb 暂无发布。

### 浏览文档与数据集

从首页点击 Docs 或打开 `http://127.0.0.1:8088/docs`。工作台服务在这个地址提供文档站首页、搜索和使用指南。YAML 预览与下载在构建时读取仓库示例，指标页从结果格式定义读取契约版本。站内的「兼容数据集」进入随当前版本打包的数据集目录。Hugging Face、ModelScope 和发布者的数据下载地址仍指向各自站点。

维护文档站时，在 [文档总目录](index.md) 中用二级标题划分栏目，用缩进列表表达子目录，再把每篇 Markdown 的相对路径加到列表中。新增指南可放在 `docs/site/`，每个文件独立成页。页面标题用 `#`，正文中的 `##` 到 `######` 会自动生成「本页目录」和跳转链接。编辑后重新构建工作台静态资源。

每个 Normalization 适配入口对应 `docs/datasets/<plugin>.md`。详情页同时展示数据列、来源、`pipeline.normalization.plugin` 和场景 YAML。「在本页查看上游 Markdown」会按需读取发布者的 README，适配说明和场景随工作台离线提供。

有适配插件匹配的内置模板时，页面展示随工作台分发的 YAML。「打开工作台场景」使用当前保存的版本，「导入场景」将页面上的 YAML 保存为自定义场景。其余数据集页面提供可下载和导入的标记 YAML。启动页根据 `"<| STR |>"`、`"<| STR? |>"` 和其他类型标记生成表单，根据行尾注释提供填写提示。数据文件和 tokenizer 由服务端挂载，API Key 可在启动时填写。生产 Trace 先按对应页面的说明生成 Parquet。

统计覆盖页面注明的完整配置、split 或发布文件。文件格式转换、归一化筛选及有效分母也一起注明。聊天长度用本地 tokenizer 统计完整请求快照，参考输出来自数据集声明或参考回答分词。System prompt 统计快照里的 system 文本。历史工具调用按快照中的 `messages[].tool_calls` 计数，同一历史随不同请求重发时会重复计入。暂时缺少完整数据的页面显示「暂无已核实的全量统计」。

多轮画像按同一 Session 内的请求顺序显示每轮输入和相邻轮输入差值的 P50、P95 及有效会话数。首轮没有差值，后续差值只使用相邻两轮输入长度均已知的会话，保留上下文缩短时的负值。

可用本地数据刷新目录画像。下面的命令只输出汇总统计，将结果更新到 `frontend/src/pages/docs/profiles.json` 对应条目后重新构建工作台：

```bash
PYTHONPATH=. uv run python scripts/profile-doc-dataset.py examples/gsm8k-sample.yaml \
  --tokenizer /absolute/tokenizer --source /absolute/train.parquet /absolute/test.parquet \
  --expected-rows 8792 --provenance 'openai/gsm8k · 740312add88f781978c0658806c59bc2815b9866 · main/train + main/test'
```

`--expected-rows` 填上游完整范围的行数，以便检查缺片。示例的 `max_rows` 低于输入总行数时，脚本仅在本次统计中将上限提高到输入总行数。若源记录需要转换或有不兼容行，说明源行数及剔除规则，并填写转换产物行数。AgentX 使用 `examples/agentx-replay.yaml` 和准备好的完整 `data.parquet`，输入使用准备产物的请求长度，输出使用原始轨迹长度。公开轨迹匿名化后缺少原始 system 文本和工具调用详情。

### 从网页启动一次 Run

稳定性压测需要检查回答时，选择「稳定性测试 · Response Inspector」。表单分别接收被测服务与评判服务的密钥。共享场景使用 Judge 专用的环境变量引用或表单占位符。工作台会拒绝被测服务的密钥引用，以及会遮盖 Inspector 凭据的重复 YAML 字段。网关接好异步响应镜像后，可以在「任务诊断」查看异常数、复核数、已保存正文和已关联判定。[启用步骤与网关接入协议](../examples/response-inspector-gateway.md)

入口是 `http://127.0.0.1:8088/#/control`（主页「开始测试」）。结果服务必须显式带上已存在的 `--config-root`，并且对 `--root` 有写权限，同时能访问该 YAML 里的数据集和 tokenizer：

```bash
uv run perf-benchmark results serve --root /absolute/results \
  --config-root /absolute/configs \
  --host 127.0.0.1 --port 8088
```

此时 `GET /api/workbench` 的 `control_enabled` 为 true。`#/control` 列出 config-root 下已有的 `.yaml` / `.yml`（含子目录）。选择一份无占位符的 YAML 后，「启动测试」发送同源 `POST /api/control/start`，正文只有 `{"config":"<相对路径>"}`。服务在创建子进程前登记任务，给 CLI 传入任务 ID、显示名及任务专属数据库路径。

选择无占位符的 YAML 后先通过 `GET /api/control/config?name=<相对路径>` 读取只读摘要，显示所选 YAML
显式声明的模型、协议、数据集与负载设置。摘要通过固定字段白名单投影，不返回原始 YAML、
端点、headers、API key、请求正文或 tokenizer 路径；凭据形态的展示字段不输出。
路径必须是 config-root 内已有的 YAML，拒绝越界与指向外部的符号链接。摘要在线程中读取，
解析失败只返回固定原因，不回显源文件内容。读取失败或未读完时网页不能启动该配置。

「设置 → 场景管理」使用 `POST /api/control/upload`，JSON 正文为 `name` 与 `content`。只接受配置目录根下的 `.yaml` / `.yml` 文件名，UTF-8 内容最大 256 KB；目录必须可写。常规 YAML 校验八个 Stage，表单模板在上传时检查插件和固定阶段配置，在启动时校验填值后的完整配置。通过后，以 0600 权限原子保存，已有同名文件返回 409，不覆盖。上传后即可在启动页选择场景。场景管理的分类纵向排列。点选列表中的场景后，可在右侧直接查看、编辑 YAML，保存前会校验。每个内置或自定义场景都可以从列表下载当前已保存的 YAML。在线编辑器通过同源管理接口读取完整 YAML。修改和删除会检查打开时的版本，防止覆盖他人的修改。内置场景的修改和删除记录保存在配置目录的 `.scenario-state/` 下，服务重启后继续生效。删除配置保留已有任务和结果。校验错误不回显 YAML 原文或凭据，浏览器不持久化 YAML。相对路径仍以服务端配置目录为基准；鉴权环境变量须在服务进程中可用。只读服务不注册上传接口。
启动详情展示进程状态和退出码；正式结果从 ResultReader 读取。

未提供 `--config-root` 时不注册 `/api/control/*`，`control_enabled` 为 false。`#/control` 标题为「当前为只读查看」，不渲染启动或取消，也不把只读服务说成可以开跑。

启动响应的 `id` 就是正式 Run ID。任务名称取“场景名 · 提交时间 · 短 ID”。受理后可立即打开 `#/runs/<id>`；SQLite 发布前显示启动登记或启动错误，发布后使用同一 URL 查看正式结果。所有 Trial 共用这个任务目录。

`GET /api/runs` 和 `GET /api/runs/<id>` 对失败任务返回相同的 `failure_reason` 文本，其他状态返回 `null`。正式任务优先采用 Run 汇总记录的 HTTP 状态码、协议错误或已知异常。启动阶段从任务登记读取已识别的配置错误、异常类型与退出码。进程中断时标明有无可读结果；已写入结果时，`result_status` 保留与任务状态不同的正式状态。缺少具体记录时说明可用证据。原因从固定诊断词表生成，汇总或登记在日志和请求明细过期后仍可读取。

失败任务的详情页在原因下展开诊断日志，并提供完整诊断日志下载。日志保留异常类型、项目内代码位置和能安全识别的错误信息。有日志的启动失败任务同样可查看。

网页提交时，后端在本次运行的配置中将 SQLite Saver 的 `settings.path` 指向任务目录内的 `results.sqlite`，将已配置的 HTML Exporter 的 `settings.output` 指向同目录的 `report.html`。场景 YAML 文件保留原值。直接执行 `perf-benchmark run 场景.yaml` 时按 YAML 中的路径写入，相对路径以该 YAML 所在目录为准。

```text
runs/<id>/
  task.json                启动登记、场景名和显示名
  task.log                 脱敏的启动诊断
  results.sqlite           正式结果
  results.sqlite.archive/
    summary/               永久汇总
    details/               请求明细
  report.html              配置 HTML 导出时生成
```

开启控制的服务在启动及之后每小时检查过期任务。`results cleanup --root <结果根>` 也可手动触发。正式任务以 Run.finished_at 加七天为截止时间，校验永久汇总、源身份及读写租约后删除 SQLite、Parquet 明细和任务日志。任务链接、汇总和聚合 HTML 保留。创建正式结果前失败的任务按登记结束时间清理日志。未封存或正在使用的结果保留到后续检查。

在已结束的工作台任务详情中选择「删除整个任务」并确认，或向 `POST /api/control/delete` 提交 `{"id":"<任务 ID>"}`。运行中或有活跃读写时返回 409。删除时整目录先移入同文件系统的 `.trash/`，立即退出任务索引，随后回收磁盘；中断的回收在维护时重试。独立 CLI 结果不提供整任务删除按钮。

网页启动的任务可在任务列表和任务详情中停止。点击「停止」并确认后，工作台等待压测进程退出，再将任务显示为「已停止」。启动、数据准备、发压和收尾阶段均可操作。停止请求随 Run ID 保存在任务目录，工作台重新连接后可继续处理。正常停止会给执行器时间写入部分结果；超出退出宽限时会终止进程，已提交的数据和日志仍可查看。

关闭浏览器标签不取消 Run。取消对该子进程发送 SIGINT 并等待收尾，已提交结果保留。控制 POST 必须是 `application/json`；请求若带 `Origin`，必须与当前服务同源。本地同时持有的进程默认最多 8 个，都在运行时拒绝新建（HTTP 429）。关闭本结果服务会取消它启动的进程并等待清理；重启后按任务目录恢复记录。遇到失去响应的旧进程时，校验其运行命令、任务 ID、任务名与输出路径后再强制停止。

### Docker 网页起 Run

执行 `bash deploy/deploy.sh` 后，打开 `http://127.0.0.1:8088/#/control`。镜像自带 19 个中文场景，列表也包含 `/work/config` 下已有的 YAML。内置场景自动采集工具 CPU 和内存。资源诊断首页优先展示已配置的推理服务，其次是已配置的设备，否则展示工具自身。指定分类的链接会直接打开该分类。

1. 选择场景。并发扫描按档位比较，开环按到达速率发压，固定并发和稳定性测试按时长运行，自适应搜索寻找满足 SLO 的并发范围。两个稳定性场景的时长以秒填写，七天为 604800 秒；模板保留 10% 请求取消概率。
2. 填写推理服务地址和所需的 API Key，工作台会查询 `/v1/models`。服务只返回一个模型时会自动选中，返回多个时可在「模型名称」下拉框搜索选择。也可以直接手填模型 ID。查询失败时页面会提示具体原因。「单轮问答 · 通用并发扫描」可直接选择已登记的数据集，其他场景按 YAML 提供的数据字段填写。选定模型后，工作台按完整模型 ID 匹配离线「Tokenizer」，可以手动更改。普通模板的 Tokenizer 为选填，数据已含归一化所需的 token 数时可留空，原始文本需要现场分词时请选用匹配的 Tokenizer。生成前缀场景必须选 Tokenizer 并填写生成参数。工作台会在创建任务前检查所选 tokenizer 能否在本地加载。
3. 需要服务端监控时，展开「服务监控（选填）」，按需填写推理引擎 Metrics URL（例如 `http://model-host:8000/metrics`）和 GPU/NPU Exporter URL（例如 `http://npu-host:8082/metrics`）。多个 Exporter 地址可每行一个或用英文逗号分隔。留空的类别不会注册抓取目标，两项都留空也能启动。
4. 填写负载参数并启动。并发档位填 `1,2,4` 时，同一 Run 依次执行三个 Trial。「每个并发档位测试的数据条数」填 `100,200,400`，三个档位分别跑 100、200、400 段对话。条数的个数必须与档位数一致，多轮对话整段算一条。自适应搜索从所填最低并发开始，每档 128 个会话，最低有效样本数 100，TTFT P90 ≤ 10 秒、平均 TPOT ≤ 30 毫秒。

开环模板填写固定 RPS 和持续秒数。其他负载写法见 [完整配置参考](../examples/config-reference.yaml)。

「开始测试」的内置场景及从数据集文档导入的新场景都预填随机种子 `2026`。留空时也使用 `2026`，手动填写的整数（包括 `0`）会用于本次测试。Run 的顶层 `seed` 控制本工具的随机决策，例如 Poisson 到达间隔。两个生成前缀的场景也用这个种子生成输入 token。重现模型采样输出还取决于推理服务。

| 所选场景 | 启动时填写的负载参数 |
| --- | --- |
| 显式并发扫描（01–03、12、14） | 并发列表和每档会话数。03 多轮还可指定活跃会话上限。例如并发 `2,8`、会话数 `20,80`，上限填 `8` 表示两档共用，填 `4,12` 表示逐档设置。表格按填写顺序预览各档。 |
| 固定速率（04、05） | 一个请求速率，多轮另填会话到达速率。 |
| 请求速率扫描（16、17） | 每秒请求数列表，例如 `0.5,2,5`，另填每档会话数 `10,40,100`。多轮模板 17 的会话到达速率在各档共用。 |
| 固定并发、稳定性、自适应 SLO 搜索（06–11） | 固定并发和稳定性场景填写并发、时长等模板开放的参数。搜索场景填写并发范围。 |
| 合成前缀（13、15） | 选择 tokenizer，填写生成参数。15 另外显示前缀预热设置，可在「场景固定参数」核对输入、输出和共享前缀长度。 |
| 多轮编码对话首轮预热（18） | 选择录制轨迹，填写预热会话数、正式并发和正式会话数。 |

**补充离线 Tokenizer**。把官方仓库的分词文件放进 `<工作目录>/tokenizer/<组织>/<模型名>/`，例如 `tokenizer/Qwen/Qwen3.6-27B/`，刷新「开始测试」即可搜索该模型 ID。Docker 容器内的根目录是 `/work/tokenizer`。保留 `tokenizer.json`、`tokenizer_config.json`、适用的词表和官方 `chat_template.jinja`。

**用已有数据集统一输出长度**。在「开始测试」选「单轮问答 · 通用并发扫描」，再选已登记的 OpenQA、LongBench v1 或 GSM8K 数据集。「每条输出长度」默认 `1K`（1024 个 token），每道题沿用原文。其余使用已有数据的内置 Chat 模板也提供这两个选项，留空沿用原有设置。

| 输出方式 | 模型可以提前结束吗？ | 每条请求的参数（以 1K 为例） |
| --- | --- | --- |
| 最多输出 | 可以，答完即可结束 | `max_tokens: 1024`、`ignore_eos: false` |
| 固定输出 | 要求生成到设定长度，需服务支持忽略结束标记 | `max_tokens: 1024`、`ignore_eos: true` |

在任务详情的「任务信息」中可以查看本次启动参数，实际输出量以服务返回的 token 用量为准。数据本身声明了强制定长或自然结束策略时，请求仍须满足该策略。回放的协议快照中已有同名请求参数时，由 Executor 在发压前检查冲突。

**生成前缀数据并压测**。选「单轮合成 · 生成前缀数据并压测」，填写模型服务、选择离线 Tokenizer，再填生成条数和并发。每条输入默认 `4K`（4096 个 token），每条固定输出默认 `1K`。可直接改成其他整数或 K 数值。共享输入比例留空时不设共享前缀，填 `0.5` 时每条 4K 输入会共享前 2048 个 token。服务需支持 OpenAI Completions 的整数 token ID 输入和固定输出预算。

```yaml
# 场景 YAML 顶层，完整可启动模板见 examples/workbench/13-generated-prefix.yaml
seed: &seed "<| INT? |>" # 工作台默认 2026，同时用于压测和合成数据
generate_dataset:
  mode: tokenid
  tokenize_prompt: true
  model: {path: "<| STR |>", context_tokens: 32768}
  sessions: "<| INT |>"       # 生成多少段单轮对话，例如 100
  input: {$field: "<| TOKENS?=4K |>", label: 每条输入长度}
  output_tokens: {$field: "<| TOKENS?=1K |>", label: 每条输出长度}
  shared_prefix_ratio: "<| FLOAT? |>" # 可选，0 到 1，例如 0.5
  prefix_groups: 1
  seed: *seed
  output_policy: fixed
```

点启动后，同一任务先在自己的 `generated-prefix/` 目录生成 `data.parquet` 与 `manifest.yaml`，再用 `tokenize-prompt` 读取精确 token ID 发压。任务可在准备或发压期间停止。生成的输入随七天明细清理，manifest 随整任务删除。

#### 256K 共享前缀预热和并发扫描

在场景列表选择「256K 共享前缀 · 预热并压测（vLLM）」，也可在场景管理下载 [完整模板](../examples/workbench/15-aisbench-prefix-warmup.yaml)。模型服务需要支持 `/v1/completions` 的整数 token ID 和 `cache_salt`。示例的每条正式请求输入 262144、输出 1024，需要至少 263168 的服务上下文。服务上限为 262144 时，可将输入减到 261120，并据此重算前缀长度。

例如第一档 `C=8`，填写前缀组数 8、生成对话条数 32，沿用默认种子 2026。共享比例 90% 对应 `floor(262144 × 0.9) = 235929` 个 token。准备阶段截取每组实际的 token ID 前缀，各发两次，共 16 条，同时最多 2 条，每条输出 1 token。预热结束后以并发 8 发完 32 条正式请求。预热和正式首个 cycle 共享 `cache_salt`，正式结果只统计该阶段发出的 32 条请求。卡数 16 用于单卡吞吐，DP 各 rank 的缓存命中以服务端观测为准。

「预热会话数」可留空，表示从全部正式输入中提取不同前缀。填 3 时只检查前三条输入；模板按组轮换，若 `C=8`，默认每组重复 2 次会先发 6 个预热请求。重复次数和预热并发都可改。这里用精确长度的合成 token ID 表达负载，AISBench 原脚本使用 GSM8K 文本构造输入。[AISBench 源码](https://github.com/rayn-zzz/aisbench_auto_tools_prefix/blob/main/aisbench_test.py)

预热总请求数默认上限为 10000。首轮或独立数据集预热按所选会话数乘以重复次数计算。前缀预热按实际不同前缀数乘以重复次数计算。工作台在创建任务前校验已能确定的超限情况，其余在前缀去重后校验。

同一 Run 内的 `scheduler.settings.sweep.values` 适用于用同一份数据比较多个并发。要实现 `prefix_groups=C`、`sessions=4C` 且每档拥有自己的前缀，在网页按档创建独立任务并依次填 `2026`、`2027`、`2028`，或执行 [串行扫档脚本](../examples/corpus/aisbench-prefix-sweep.py)。脚本默认从 2026 开始，每档加 1。

```bash
uv run python examples/corpus/aisbench-prefix-sweep.py 8 16 32 \
  --base-url http://127.0.0.1:8000 --model SERVED_MODEL \
  --tokenizer /path/to/model/tokenizer --context-tokens 263168 \
  --output results/prefix-sweep-2026
```

每档生成 `generate.yaml`、`run.yaml`、带种子的 `data/manifest.yaml` 和独立的 SQLite 结果。启动前加 `--plan-only` 可以先生成 YAML 检查参数。服务若需要鉴权，可通过环境变量 `PERF_BENCHMARK_API_KEY` 提供。

#### 多轮编码对话的首轮预热

选择「多轮编码对话 · 首轮预热并压测（vLLM）」。若数据有两段对话 A、B，各有两轮，预热会话数填 1、正式会话数填 2，工具先发送 A 的第一轮。正式阶段从头回放 A、B 的全部四轮。预热请求单独记录，正式请求计数为 4。同一对话各轮按顺序执行。LongCodeBench、SWE-bench 的运行轨迹可按每轮一条记录导出，字段见[多轮输入示例](datasets/openai-messages.md)。原始任务题面需要先生成对话轨迹。模板 15 和 18 都要求独占支持前缀缓存和 `cache_salt` 的 vLLM 服务。

只想让服务先跑几次时，准备阶段的 `warmup_requests` 按会话和轮次顺序发送指定数量的请求，使用独立缓存域。要用另一份数据预先填充缓存，可参考[独立预热数据集 YAML](../examples/corpus/cache-warmup-dataset.yaml)，通过 `cache_warmup.sessions` 设置条数。这两种用法及缓存隔离要求见[服务准备配置](experiments-and-control.md)。

**维护表单模板**。在「设置 → 场景管理」可以下载或编辑 YAML，点「查看启动表单」会打开当前场景。每个 YAML 定义一个场景，`name` 为场景名。完整字段值使用 `"<| STR |>"`、`"<| INT |>"`、`"<| FLOAT |>"`、`"<| BOOL |>"` 或列表类型 `STR[]`、`INT[]`、`FLOAT[]`。类型名默认表示必填，加 `?` 表示可选。例如 `"<| INT?=2 |>"` 会预填 2，清空后仍使用 2。没有默认值的选填项留空时省略。填写的 `0` 和 `false` 会保留。行尾 `#` 注释是输入提示，普通 YAML 值固定。用标量锚点和别名可复用一次填写的值，例如搜索起点引用最低并发。

```yaml
# turn-closed-loop 的 scheduler.settings 片段
sweep:
  axis: max_concurrency
  values: "<| INT[] |>"  # 输入并发档位，例如 1,2,4
stop:
  session_count: "<| INT[] |>"  # 每个并发档位测试的数据条数，例如 100,200,400
on_exhausted: cycle
```

模板可以通过 `$field`、`label` 和 `options` 指定字段类型、显示名称和布尔选项。下面两行来自登记数据集场景的 `request-parameters` Hook。工作台在启动前将 `1k`、`1K` 或 `1024` 都转成整数 1024，将所选方式转成布尔值。场景可用 `workbench.dataset.normalization_defaults` 为指定适配器补齐登记时留空的数据参数，例如 LongBench v1 的 `output_tokens`。参见[完整的启动模板](../examples/workbench/14-catalog-single-turn.yaml)。

```yaml
parameters:
  max_tokens: {$field: "<| TOKENS?=1K |>", label: 每条输出长度}
  ignore_eos: {$field: "<| BOOL?=false |>", label: 输出方式, options: {false: 最多输出, true: 固定输出}}
```

「设置 → 监控配置」保存本浏览器的默认推理引擎和 GPU/NPU Exporter 地址，并显示工作台服务返回的 Grafana、Tempo 状态。没有健康探测结果时显示「未探测」。新建测试时，只有模板声明了对应监控占位符，页面才填入默认地址。用户可在本次测试表单里覆盖或清空，已启动的任务沿用各自的配置。

监控地址使用 HTTP(S)，地址和路径须去掉凭据、查询参数及片段。浏览器读取旧配置时会清除无效地址，保留同一列表里的有效地址，并在监控设置中提示重新填写。

内置模板的 `observation.targets.gpu` 使用 `"<| STR[]? |>"`。在 GPU/NPU Exporter 输入框每行填一个 URL，或用英文逗号分隔，逗号后可以加空格。页面去掉每项两端的空白，以 JSON 字符串数组提交。推理引擎字段 `observation.targets.engines` 沿用 `"<| STR? |>"`，多个 URL 每行一个。启动时服务端逐个校验 URL，生成保留协议与路径的 Observation 目标。省略端口使用 HTTP/HTTPS 默认端口，省略路径使用 `/metrics`。直接运行 CLI 时仍使用目标对象列表。

保存后在工作台「上传场景」选择 YAML 并点击「校验并上传」，即可用同一张表单启动。网页模板的 `pipeline.executor.settings.api_key` 用 `"<| STR? |>"` 标记；启动时密钥通过该任务的子进程环境传入。子进程在 `results` 容器内运行，每次写入独立的 `/work/results/runs/<任务ID>/results.sqlite`。关闭标签页后测试继续运行；停止服务时发送 SIGINT 并等待收尾。部署的 Nginx 默认仅在宿主机回环地址发布工作台。

内置场景从网页启动后均生成 HTML 报告。任务结束后，在「任务信息」中点击「下载 HTML 报告」。直接运行场景 YAML 的 CLI 任务遵循模板自己的 exporter 配置。

场景源模板位于 `examples/workbench/`，发布副本逐份归档在 `perf_benchmark/app/scenario_templates/`。更新内置模板时同步两处 YAML。工作台从安装包自动读取归档，Docker 和本机启动脚本共用这些默认场景。本机脚本将上传的 YAML 放在仓库下的 `workbench-configs/`，Docker 使用 `/work/config/`。已有自定义 YAML 可以通过 `--config-root` 指定目录，例如 `scripts/start-workbench.sh --config-root examples`。显式设置 `PERF_WORKBENCH_PRESETS` 可替换内置模板来源。

本机启动脚本默认用仓库目录作为工作目录。可将 `PERF_WORKBENCH_WORK_ROOT` 指向包含 `datasets/`、`tokenizer/`、`targets/` 的其他目录。`PERF_WORKBENCH_OBSERVER_BIND` 设置 Observer 监听地址，`PERF_WORKBENCH_OBSERVER_HOST` 是采集端可访问的主机名，`PERF_WORKBENCH_OTLP_ENDPOINT` 是压测进程访问的 Trace 接收地址。Docker 默认使用 `/work`、`results` 和 `http://observation:4318/v1/traces`。

工作台表单模板已开启 Observation 时，可用 `PERF_WORKBENCH_TRACE_MODE=observe` 启用请求 Trace，模板内显式的模式优先。`PERF_WORKBENCH_TRACE_SAMPLE_RATE` 可覆盖模板采样率，例如诊断环境设为 `1.0` 时采样全部请求。这两项部署设置也适用于使用自定义服务发现目录或省略 `discovery_dir` 的模板。

### 登记数据集并绑定场景

在「设置 → 数据集管理」上传文件或文件夹，也可以直接选用已放在部署数据集目录中的资源。点击该资源的「登记」，选择能识别记录字段的数据适配器（Normalization 插件）。显示名称默认使用本地资源名称，保存后就可以在「开始测试」的兼容场景中选用。来自 Hugging Face 或 ModelScope 的数据可先下载，再按本地文件登记。

| 数据来源 | 怎么填 |
| --- | --- |
| 单个 `openqa-sample.jsonl` | 工作台会识别 JSON / JSONL。选择 `openqa` 即可保存。 |
| 目录内的 `train/` 和 `test/` | 选择数据格式。在更多设置中可以指定相对路径，也可以添加第二个读取范围，让场景分别选这两批文件。按需启用「递归读取子目录」。 |
| Hugging Face 已保存目录 | 工作台识别目录根部的保存信息。无分区时直接读取，只有一个分区时自动使用它。有多个分区时，从实际名称中选择，优先预选 `train`，否则预选第一个。手动指定其他保存目录时，可在更多设置中填写其分区。 |

工作台自动为单个来源保存一个名为 `main` 的读取范围。普通文件按路径读取。有多个范围时可以指定场景优先使用哪一个，也可以自定义单个范围的名字供固定场景引用。

「文件读取方式」按格式显示可用选项。普通 JSONL 每行读一条记录，所有选项都可以留空。如果 JSON 形如 `{"data":[…]}`，在「记录数组所在字段」填 `data`。CSV / TSV 可调整列分隔符，首行没有表头时可以手动填写列名。JSON、CSV 和纯文本都可指定文件编码。

选择数据适配器后，下方会显示它支持的数据集参数。每项都标出对应的 YAML 字段名，取值和默认值见[配置参考第 7.1 节](../examples/config-reference.yaml)。`openqa` 固定读取 `question` 和 `chatgpt_answers`，可直接保存。`longbench_v1` 的「输出 Token 数」填正整数，例如 `256`。`mooncake_hf` 可以逐行添加字段映射，例如把目标字段 `messages` 对应到原始记录的 `trace.messages`。要过滤记录，可添加一条条件，字段路径填 `meta.task`，匹配文本填 `chat`。

「运行时必填」的参数可以在这里填写，也可以由场景提供。留空时，登记只保存你实际填写的值。启动时工作台合并数据集和场景设置，由适配器校验并应用默认值，同一参数只能在一处填写。Tokenizer 路径、多轮对话和实时续写由场景设置。

下载「单轮问答 · 通用并发扫描」可得到完整的工作台模板。其他 OpenAI Chat 单轮数据可以通过新增场景声明不同的兼容插件。固定场景使用「编辑登记」中展示的 ID，可选地锁定范围。如果场景原来绑定的是在线仓库，先登记下载好的本地数据，再把场景中的固定 ID 换成新登记的 ID。

```yaml
workbench:
  dataset:
    fixed: "0123456789abcdef0123456789abcdef" # 替换为实际登记 ID
    source: test                            # 可省略，届时使用默认范围
pipeline:
  loader:
    plugin: hf-datasets
    settings:
      batch_rows: 128
      cache_dir: /work/cache/datasets
  normalization:
    settings:
      tokenizer_path: "<| STR? |>" # 原始文本要按模型分词时选择本地 Tokenizer
  # 其余阶段按完整模板填写
```

给通用场景使用 `workbench.dataset.accepts: [openqa, longbench_v1, gsm8k]`。工作台读取该声明，然后把 Loader 来源和 Normalization 插件写入子进程实际使用的标准 YAML。完整的原生运行配置仍可直接写 `pipeline.loader` 和 `pipeline.normalization`，由 CLI 或工作台启动。任务的 `task.json` 保存此次使用的登记 ID、版本、范围、Loader 设置和数据适配参数。登记保存在 `--config-root` 下的 `.dataset-bindings/`，迁移时随场景配置目录和资源目录一起复制。

### 在场景中直接配置数据路径

场景 YAML 的占位符决定字段是否必填，行尾注释提供普通字段的提示。数据集和 Tokenizer 的选项及目录说明由后端随场景预览返回，使用当前部署的工作目录。Docker 默认显示容器内的 `/work/datasets`，宿主机文件放到 `BENCHMARK_DATA` 指定的目录。

- 把文件放到 `datasets/<显示名称>/`。例如 `datasets/openqa/openqa.jsonl` 显示为「openqa」。工作台按当前场景的文件格式列出可选数据集。
- 文件型场景将选择结果填进 `pipeline.loader.settings.data_files`。文件路径只读该文件。目录默认读取当前层中与 `settings.dataset` 格式匹配的文件。需要遍历子目录的场景可固定设置 `settings.recursive: true`。递归读取会跳过隐藏文件和符号链接。
- 训练集和测试集分别放到 `datasets/<显示名称>/train/` 和 `datasets/<显示名称>/test/`，在下拉框选择对应范围。文件型场景的 `split: train` 是文件读取器的逻辑名称，实际范围由选中的文件或目录决定。
- Hugging Face `save_to_disk` 保存的目录放到 `datasets/<显示名称>/`。自定义场景使用 `hf-datasets`，在 `settings.dataset` 用字符串占位符，省略 `data_files`，并用 `settings.split` 指定要读的分片名称。
- 文件型场景也可以手输数据集目录内的相对路径或绝对路径。补充文件后刷新页面。已有 Docker 场景中的绝对路径 `/work/data/…` 要改为 `/work/datasets/…`。

在「设置 → 数据集管理」可把文件、文件夹或两者一起拖入上传区，也可以点「选择数据」浏览本机。「Tokenizer 管理」提供相同的「选择资源」入口。单个文件夹保留 `train/`、`test/` 等内部路径，一次拖入多个文件夹时也会保留各自的文件夹名。填写显示名称后点击上传，Tokenizer 可使用官方模型 ID，例如 `Qwen/Qwen3.5-4B`，以便场景表单自动匹配。页面显示传输进度、平均速度和预计剩余时间，传输完成后等待服务器校验和发布。失败的上传会清理临时文件。每次最多上传 20 GiB 和 10,000 个文件。同名资源须另取名称。删除时会显示实际路径并要求确认，运行中的测试结束后才可删除。删除文件会同时移除关联的数据集登记。只需移除选择项时，可在「编辑登记」中注销并保留文件。

上传保留数据原有结构。选择场景时，`loader` 决定文件读取范围，`normalization.plugin` 决定数据记录的字段和如何构造请求。可对照以下示例。

| 示例 | Normalization | 数据记录 |
| --- | --- | --- |
| `01-sweep-single-openqa.yaml` | `openqa` | `question` 和包含文本答案的 `chatgpt_answers` |
| `02-sweep-single-longbench.yaml` | `longbench_v1` | `question`，输出长度由场景设置 |
| `03-sweep-multiturn-sharegpt.yaml` | `sharegpt` | `id` 和由 human、gpt 成对组成的 `conversations` |
| `06-fixed-multiturn-swe-20min.yaml` | `openai-messages` | 已转换的请求快照，含 `id`、`token_name`、`created` 和 `messages` |

Docker 的工作台服务需对 `BENCHMARK_DATA` 和 `BENCHMARK_TOKENIZER` 挂载有写权限。独立的命令行工具容器以只读方式挂载相同目录。

### QA：启动 → run_id → `#/runs/:id`

1. 用不带 `--config-root` 的 `results serve` 打开 `#/control`。页面是只读查看，没有「启动测试」按钮；`POST /api/control/start` 返回 404。`#/runs` 仍可浏览已有结果。
2. 换上可写 `--root` 和含有一份 YAML 的 `--config-root` 后重启。`#/control` 的配置下拉出现该相对路径。
3. 选中 YAML，点「启动测试」，检查返回的 ID 与当前任务详情 URL 中的 ID 相同。
4. 再次提交同一场景，检查两个显示名、结果和 `runs/<id>/` 目录互相独立。
5. 运行中可以取消任务。终态任务可在详情确认整任务删除；其他任务及其报告继续可读。
6. 重启工作台，任务列表从登记和封存结果恢复。工作台不通过持久化 PID 向陌生进程发信号。

启动页提供任务列表入口。任务中心每页显示 50 个任务，可以按状态筛选，切换筛选条件会回到第一页。鼠标悬停、键盘聚焦或点击「失败」可查看该任务的失败原因。详情页也会显示相同的原因，任务日志在保留期内可下载。只有进程退出码或异常类型时，页面显示已记录的信息。
7. Docker 执行 `bash deploy/benchmark/deploy.sh up` 后，从列表选择内置场景，填写目标和数据并启动，确认出现本次 Run 的结果。再次选择同一场景时显示该模板的输入项和填写提示。

开发热更新使用 `npm run dev`，Vite 将 `/api` 代理到 8088 并保留 Host，与同源校验一致。不能通过放开 CORS/Origin 调试控制 POST。
本地 `--grafana-url` 配置浏览器可达的 Grafana 地址及其子路径。独立部署 Observation 时，`GF_SERVER_ROOT_URL` 可指定 Grafana 的入口，例如 `http://127.0.0.1:18089/grafana/`。工作台的 `--prometheus-url` 用于原生资源曲线。

## 页面操作与数据语义

- 启动成功后进入该任务详情的「压测现场」。首屏显示选中轮次和统计范围内的 TTFT P90、TPOT 均值、ITL 均值、E2E 均值及请求吞吐。趋势图下方直接显示准备数据、执行测试、收尾结果各步骤的状态和耗时。进行中的已用时间随阶段接口更新，结束后显示记录的耗时。阶段生命周期可重叠。
- 「压测现场」默认展示 TTFT、整体输出 Token 吞吐和实测并发三张图，展开更多指标后展示六张图。固定桌面三列；每张图可以切换指标，分布统计统一选择 Mean/P99、单一分位或全部分位，标量保持 `value`。
- 六图上方提供并发流：光轨密度表达本轮桶平均并发相对所选范围最大桶均值的强弱，两侧显示真实平均并发与完成响应的输出吞吐。运行中跟随最近完整的 10 秒并发桶；首桶完成前显示等待，尚未结束的桶保留未知并继续显示在完整曲线中。历史现场默认以 8× 循环回放已保存的最终统计桶，支持暂停、速度、拖动和完整曲线。六图共享时间游标、当前桶读数，历史曲线随桶推进展开；回放不重算正式结果，也不还原桶首次发布的时刻。光点不是独立请求或 token，未知桶不补零，不同轮次分别展示。并发流复用原有并发与输出吞吐查询；播放时钟不产生新请求。隐藏页面或整个监控区离屏暂停，减少动态效果设置下默认静态查看。
- 监控图共享所选轮次与时间范围，任一图的时间框选应用于整个现场。下方“更多过程指标”默认查看输入 Token，与请求 Top 5 并排；最下方为推理服务、GPU、工具自身三个资源区。中央切换结果视图时，下方摘要仍保留。顶部成功、失败、取消计数始终标明为 Run 累计。
- 指标选择器覆盖全部十四种已保存时间序列：四种延迟、输入/输出 Token、整体输入/输出/总吞吐、每请求 prefill/decode 吞吐、实测并发、每输出事件 Token 估算与投机接受代理估算。仅为接近视口的图启用查询与绘图，已有读取队列仍限制最多四个并行请求；切换指标或离开视图时撤销旧查询。时间桶吞吐使用柱图，其余使用折线。
- 时间图共享时段。整体吞吐按响应完成时间归桶，使用每个固定十秒桶内已提交的 Token 总量除以十秒；请求处理速率仍来自轮次正式汇总，不从曲线补算。拖选后，下方 Top 5 按该时段筛选；顶部指标仍使用所选统计范围，不随框选重新计算。只有一个采样时刻时明确提示无法观察趋势。可暂停自动更新，暂停期间筛选与手动刷新仍可使用。
- 完整结果页的 Token 缓存分组展示所选范围已提交的正式汇总；目前没有缓存的已存时间序列。客户端投机代理估算不能替代服务端真实接受率。工作台资源区展示推理服务、GPU 与工具自身的诊断摘要。独立诊断页对这三类显示原生趋势；日志、CPU 分析以及展开后的完整看板由 Grafana 承载服务端缓存、投机、PD、Trace 与 Profile。没有 Nsight 面板。未采集的数据保留不可用原因，不用零补齐。
- 请求 Top 5 从所选范围全部已提交最终 Turn 中按正式 E2E 降序取五条，不以当前请求页或 Trace 采样子集代替排名。TTFT、TPOT、ITL Mean、E2E 统一显示为毫秒，输入/输出/缓存 Token 沿用正式记录；缓存未上报与真实零值分开显示。新测试保存每个最终 Turn 的 ITL 均值，历史结果缺失则标注不可用，不根据 Trace 补算。
- 点击 Top 请求进入完整请求页并选择该 Turn；“完整 Trace”进入独立的请求与 Trace 页。Trace 页保留按执行顺序每页六条的请求切片，选中后读取完整正式指标、客户端终态区间与采集覆盖，最多展示前八十个区间。翻页保留所选请求，筛选变化回第一页并清除旧选择。分页、截断、未采样、关闭 Trace 和过期均明确提示。输出事件不等于 token，客户端区间不代表服务端处理阶段。
- 「测试中心」按开始时间倒序列出任务，每页五十条，并用计数区分全部、进行中和已结束。可按名称、任务编号和状态筛选。运行中的成功、失败、取消计数显示为「—」，提示结束后汇总，不生成进度或 ETA。同名任务同时显示短 ID，重复 ID 禁止进入。页头可开始测试或进入结果对比；没有底部勾选栏。汇总长期保留，请求明细保留七天。
- 任务详情的左栏在压测现场、测试结果、请求和资源诊断之间切换。「返回任务中心」恢复列表的搜索、状态筛选和页码，从列表可打开其他任务。默认图表总览提供图表分组跳转。
- 一次「测试任务」（Run）可包含多个「测试轮次」（Trial），每轮对应一组负载设置或一次重复测试。结果首屏按所选轮次和统计范围读取已保存的关键指标。任务汇总缺少关键指标且页面未指定轮次时，默认显示第一轮，可在指标旁切换轮次。跨轮次图表和明细继续保留每轮数据。TTFT 为首个输出耗时，TPOT 为每 token 输出耗时，E2E 为请求总耗时。解释和原始数据可从图表及统计表查看。
- 「轮次汇总」在图表下方展示 Trial 明细。默认图表依次为 TTFT P90、TPOT 均值、ITL 均值和 E2E 均值。在「设置 → 图表 → 测试结果 → 轮次汇总图表」可更改每张图的指标和统计值，保存后应用于本浏览器。
- 「测试结果」默认选中轮次分析，图表总览、指标统计与测试记录可在该页标签之间切换。请求明细与请求 Trace 共用请求筛选、分页和选中请求。进入资源诊断时保留轮次与现场时段。结果图按每轮目标并发、Request rate 或 Session rate 对照最终统计；横轴来自已保存的类型化负载事实，不解析任务名称。请求/Token 吞吐和延迟分位值使用负载点图，吞吐与延迟使用散点图，输入/输出 Token 使用分组柱图，成功/失败/取消使用堆叠柱图。缓存覆盖和代理估算独立呈现。结果图没有时间横轴或序列查询，链接中的过程时段不影响正式结果图。
- 图表总览先呈现请求延迟，再呈现负载与产出、请求组成与执行结果。用一次跨轮次正式指标查询，高亮轮次不隐藏其他轮次；相同负载的重复轮次保留独立身份，不连线推断未测容量、不合并分位数。没有目标负载的轮次可按独立轮次查看，数值横轴明确提示未纳入的轮次。负载上限、目标到达率和实测吞吐分别表达；没有资格证据时不宣布容量达标。图进入视口附近才挂载，时间图和结果图共用一次本地图表库加载。
- 「指标统计」保留分类矩阵：列为指标及单位，行为 Mean、P50、P90、P95、P99、Min、Max；其他统计、样本数和次要指标按需展开。整体吞吐等标量使用单行汇总，不补造分位值；多个轮次各自成表，不混合计算。「测试信息」提供条件、统计口径和原始记录。
- 在「测试记录 → 任务配置与结果导出」中，可以预览或下载本次托管任务的公开启动参数，包含实际填写的 seed、模型标识、并发与速率列表、各档会话数或并发倍率、取消触发条件、扫描 SLO 阈值、生成数据与预热参数。绑定了登记数据集时记录其 ID、版本和读取范围。生成语料之前，工作台按公开字段清单保存 YAML，并根据任务启动目录区分本地数据集与同名 Hub 仓库。预览和下载会省略服务地址、请求正文、凭据、任意扩展参数和本地路径。对于此前保存的公开 YAML，预览和下载会省略来源无法核实的数据集名称。启动记录随任务一起保留和删除。直接从命令行运行的任务和引入此功能前的任务没有启动记录。
- 任务结束后可下载全轮次指标 CSV 与 HTML 报告。CSV 含各轮次各统计窗口的正式指标、统计项、原始精度的数值与单位、可用状态和原因、样本数及公式版本，覆盖失败或取消任务已有的正式结果。下载包含所有轮次，与界面当前筛选无关；逐时间桶序列与请求明细由各自页面提供。优先下载已有 HTML；缺少文件时根据正式结果临时生成。请求明细过期后仍可通过永久汇总导出。
- 过程监控图、结果图表和矩阵的耗时统一显示为毫秒，比例显示为百分比；单位换算只作用于显示副本，不修改正式记录。样本数有独立单位。矩阵数值和结果图来源可展开核对原始值、统计范围及不可用原因。零值保留为零；矩阵中 `N/A` 表示已有不可用记录，`—` 表示没有该项统计。
- 手动时间筛选只在现场的「设置精确时段」和诊断视图内提供，使用毫秒时间戳，结束时间可填 `now`。编辑保留草稿，点击「应用时段」或按 Enter 一次提交起止范围，输入期间不查询；无效或反向范围保留已应用时段和所选请求。离开现场后卸载时间图及其查询。
- 工作台链接中的 `panel=scene|results` 显式选择中央视图；未指定时按 Run 状态选择默认值。完整页为 `/runs/:id/results`、`/runs/:id/trace` 和 `/runs/:id/diagnostics`，请求页仍为 `/runs/:id/requests`。页面跳转保留轮次与时段，改变范围清除旧请求选择；统计内容使用独立 `view` 参数。完整结果页支持方向键切换分析视角，矩阵超宽时局部横向滚动。
- 一个「请求」（Turn）可以有多条「执行记录」（Attempt），重试会增加记录。请求页默认每页 50 条、最大 1,000 条；精确请求/会话 ID 和跳过条数位于高级筛选。列表常显请求身份、状态、TTFT、TPOT 和 E2E，每项数值携带正式记录中的单位，不把秒与毫秒混用；零值与不可用原因分别保留。详情在选中请求下展开，一次只打开一个请求，来源、Token 用量、执行记录、精确计时和计算规则按需查看。仅保留桌面表格布局，展开按钮直接可见；关闭详情后焦点回到对应入口。深链接或翻页使所选请求不在当前页时，仍明确显示所选请求详情。筛选和浏览器前进后退继续由 URL 恢复，切换请求重置 Attempt 页码；跨页缺失的等待时间不补零。
- 「结果对比」选择基准与候选两个已结束任务，支持搜索、分页、更换与交换，无需复制任务编号。需要轮次时，唯一轮次写入 URL，多个轮次保留选择；显式无效轮次阻止比较。结论、证据缺口和简洁数值在前，指标与允许变化的条件在「高级比较规则」里展开。比较仍由「比较结果」提交，不自动比较。两个任务都有效时，「按目标负载查看轮次分布」按目标并发、Request rate 或 Session rate 对照各 Trial 的整体窗口最终统计；重复负载保留独立点，单位不同时分图，缺失和不可用数据不画成零。每个 Run 只读取 Trials 与整体 Metrics，没有过程时间查询，也不在浏览器重新聚合。
- 跨 Run 图用于查看数据差异，正式比较仍选择一组基准、候选及各自 Trial，检查原有测试条件和负载有效性。支持交换基准与候选，Trial 随对应 Run 交换；更换一侧不会改变另一侧。未设退化上限只展示差异；负载证据未满足要求时，不据此判定服务容量。比例显示为百分数，原始比较数据保留在高级详情。
- 任务中心、工作台、对比与详情页共享浅色背景、字体、细边框与清晰键盘焦点。全局入口集中在主页，功能页使用左上角返回与页面名称；任务内部保留现场、结果、请求和诊断之间的操作。颜色与基础尺寸集中在 `styles.css` 的 `--wb-*` 变量，D3 图表共用 `chart-theme.ts` 的坐标轴、图例与提示框样式。
- 「资源诊断」的推理服务、GPU / NPU、工具自身显示工作台原生曲线。状态会区分采集未配置、Prometheus 不可达、所选时段无样本和超出保留期。日志、CPU 分析和「打开完整 Grafana 看板」在新标签页打开 Grafana。与正式分位数不同，看板里的 `histogram_quantile` 是 Prometheus 估算值。
- 配置 `grafana_url` 后，完整看板和当前可用的诊断页面可以直接打开。监控地址是 `{grafana_url}/d/perf-run`：`var-run` 为当前 Run，`var-trial` 为当前 Trial，未选 Trial 时为 `$__all`，`from`/`to` 为当前时段（未手选时用该 Run 的起止，进行中的结束为 `now`），并带浏览器 IANA `timezone`。请求详情打开 Trace 时，Explore 同样带 `var-run`、该请求所属 Trial 的 `var-trial`、已选 `from`/`to` 和 `timezone`。`panes.workbench.queries[0].query` 是该 Turn 或 Attempt 已记录的 Trace ID，同条查询带 `turn_id`，Attempt 另带 `attempt`；`panes.workbench.range` 使用已选时段，未选时保留该请求自己的起止。原请求页面保留 `selected_turn`。隐藏或缺失的诊断入口会显示原因，正式结果仍在 `http://127.0.0.1:8088/#/runs` 查看。会话 ID 用于筛选请求页面。这不改变 `observation.enabled` 默认 `false`。契约与用户手册 [6.1](user-guide.md#61-工作台到-grafana-的身份跳转) 相同。
- 请求证据仍可展示已保存的客户端终态区间与采集覆盖；确认 Trace 导出关闭时不显示「查看请求 Trace」，也不据此补出逐输出事件或服务端区间。

API 字段和参数仍使用 Run/Trial/Turn/Attempt、metric、window 等技术标识；页面中文只负责解释用途，不改变身份、统计范围、公式或可用性。列表 total 和本页在同一事务读取，不承诺运行中跨页数据冻结。原始值与错误信息可通过提示或高级详情核对。

`GET /api/runs/{id}/trials` 直接透出已经保存的 `load_profile`、`resource_limits`、`comparison`、`repetition`、`validity`、`execution_status`。未产生正式事实时为 `null`，不从配置名称或通用 metadata 反推；它们不引入第二套测量或聚合路径。

`GET /api/runs` 可使用 `group=active|history` 和 `page_size=1..50`，未指定 group 时仍查询全部任务，按开始时间倒序。返回的 `counts.active/history/total` 是筛选前目录计数；`total` 是当前筛选匹配数。测试中心使用一份未分组目录，每页 50 条，不为每张卡片逐个请求详情。正式比较使用 `baseline` 与 `candidate`，各自 `_trial` 指定轮次。任务中心没有勾选栏。地址里的 `runs=` 列表只用来填入这一对任务，页面不提供四个 Run 并排的勾选对比。

活动页面按5秒更新，只读可见区域；请求并发最多4，不累积刷新批次。隐藏tab暂停刷新，终态重取可见数据后停止周期刷新，仍可手动刷新。请求 Top 5 是独立快照：进入视野时读取当前范围，切换范围读取相应快照，之后使用“刷新 Top”更新；显示查询时间，不参与五秒或页面全局刷新。排序需要扫描所选范围，十万 Turn 本地诊断为 2.615–2.842 秒，不能视为恒定开销或百万级验收。服务端读取仍是4活动/最多32总pending，503按Retry-After退避。

资源摘要只查询既有 Prometheus 的三组固定指标，所选时段末五分钟、每条最多六十个查询格点；工具、服务和 GPU 分别最多十、六、四条系列，并显示截断状态。同指标的不同目标分别显示，身份按完整标签确定；GPU 使用来源 instance 和 gpu 编号，UUID 只作可选元数据，MIG 实例不混入设备级面板。每组响应最多 4 MiB，操作总超时四秒，服务复用总计 12、单来源 12 的连接池。资源按 Run 关联，不能视为选中 Trial 独占；未配置、过期、无样本、后端不可达、无效响应与来源样本落后分别显示。主进程重放样本排除，不用重放时的 CPU/RSS 代表原压测。

数值与来源时间在同次查询中配对：CPU/RSS 使用外部采样开始时间，4 秒内且完整覆盖才可用；GPU 使用 Prometheus 样本时间，15 秒内可用；服务和其他预览为 30 秒。Prometheus 样本时间不能证明硬件或 exporter 缓存刚更新。历史逐点按自身评估时间判断，摘要明确为“截至所选结束时刻”；不把重复采用同一样本的查询点称为新采样。图表横轴保留所选范围末五分钟，缺测/过期断线，孤点仍显示；零有效，最新缺失主值为“—”，旧值以“上次观测”单独显示。查询失败隐藏缓存图并标记最后成功查询时间，不将旧数据标为当前可用。

共享 GPU 专页的横轴、查询起止和点数使用与 Run 时段相交后实际提交给 Prometheus 的查询网格。资源概览使用共同视口。

summary永久；SQLite与完整Parquet details从Run.finished_at起保留七天。410/detail_expired撤下旧详情，汇总/趋势/比较仍可用。404源缺失、409身份改变或重复ID分别报错，不能改读其他文件掩盖。超过10,000曲线点要求缩短时段/选择Trial，不静默截断或抽样。无明细/分布时不能通过前端恢复任意CDF。

## Docker与协调目录

标准 `results` 容器可写结果根，带 `--config-root /work/config`，并挂载与工具箱相同的数据、tokenizer、targets 和 logs。网页压测操作见 [Docker 网页起 Run](#docker-网页起-run)。Nginx `workbench` 容器发布 `127.0.0.1:${WORKBENCH_PORT:-8088}`，`/` 转给 `results:8088`，`/grafana/` 原样转给 `observation:3000`，保留 Host/Origin 和 Grafana Live WebSocket。Benchmark 和 results 共享独立 `result-coordination` 卷，用于 writer/reader 租约及清理互斥；协调文件不是正式结果。所有读取、writer 与 cleanup 须使用同一协调根和一致的规范化结果路径，保证活跃租约阻止删除。

本机进程使用相同用户缓存下的`perf-benchmark/result-sealing`。跨用户/容器启动时须保持共享协调目录，不能仅复制活动SQLite。正式格式、七天期限、源身份校验和原子封存不受协调文件位置影响。

复制 `deploy/.env.example` 为 `deploy/.env`。看官方结果只执行 `bash deploy/benchmark/deploy.sh up`，再执行 `bash deploy/benchmark/deploy.sh smoke`。smoke 把 LongBench mock 写入 `/work/results`，`http://127.0.0.1:8088/#/runs` 应出现 `02-sweep-single-longbench`。只执行 `up` 时列表仍为空，因为工作台只扫描该目录。这条路径不启动 Observation。Grafana 密码和 `bash deploy/observation/deploy.sh up` 只在要打开“监控与排查”时才需要。这条 `up` 是 minimal（Grafana、Prometheus、Tempo、Alloy）。日志和 Profile 用 `bash deploy/observation/deploy.sh up full`。官方数字仍在 `http://127.0.0.1:8088/#/runs`；Grafana 不是结果来源。打开 `http://127.0.0.1:8088/benchmarks` 可以选择 Perf 或 Eval。Compose 的 `EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`，`EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`。脚本按 `uname -m` 固定 `linux/arm64` 或 `linux/amd64`，并在 SVE 探测失败时设置 `OPENSSL_armcap=0`；细节见[用户手册 7.1](user-guide.md#71-宿主机前置)。`WORKBENCH_PUBLIC_URL` 是唯一浏览器公开 origin，默认 `http://127.0.0.1:8088`；改 `WORKBENCH_PORT` 时同步改公开 URL。该 URL 只允许 HTTP(S) origin 或根 `/`，拒绝非根路径、凭据、query 和 fragment。容器 DNS 不是浏览器地址。

远程访问使用 SSH 隧道或 HTTPS 反向代理到宿主机 loopback 端口。外层代理必须保留工作台 `/` 与 Grafana `/grafana/` 路径，并转发原始 Host、Origin、`X-Forwarded-Proto` 和 WebSocket Upgrade。标准网关不支持工作台 `/bench/` 这类子路径。

Grafana 的 `root_url` 默认为 `<公开 origin>/grafana/`，`serve_from_sub_path=true`。固定看板使用 Grafana 自己的登录和导航。标准部署的 3000 端口仅在 Docker 网络内开放，浏览器和管理员通过网关的 `/grafana/` 访问。

## 构建、分发和验证

正式比较在至少选择两个测试后显示设置。指标、统计项和窗口从
`GET /api/runs/{id}/comparison-options?window=overall&trial=<可选 Trial ID>` 取得，
可选条件复用 Standard Metrics 正式比较的条件目录。接口仅投影持久化指标的名称、单位、可用性与原因，
不重算指标，也不返回条件值。页面以选择器和条件复选框写入原有 URL 标识；每个比较窗口按所选身份读取。
未记录的 URL 选择明确标记，不静默换成其他指标。正式判定仍由 `POST /api/compare` 执行，
勾选允许变化不会消除条件未知、数据不可用或负载资格不足。

```bash
# 先按 benchmark-hub.md 准备 .build/benchmark-hub/ 的固定版本 wheel。
sh scripts/build-release.sh --out-dir dist
uv lock --check
uv run pytest
cd frontend
npm run typecheck
npm test
npm run format:check
npm run test:e2e
```

Playwright测试连接真实aiohttp和保留于`/tmp/perf-query-optimization-20261012`的冻结SQLite/Parquet；需先安装其匹配的Chromium。可用`PLAYWRIGHT_CHROMIUM_EXECUTABLE`选择已验证的同版本浏览器二进制。CI纯组件测试不依赖该本机冻结目录，真实浏览器验收单独记录。

`scripts/build-release.sh` 要求先暂存固定版本的共享总首页 wheel，检查锁文件后构建前端，再由 maturin 把静态产物写入 perf wheel/sdist。输出目录同时携带共享 wheel 和 manifest，sdist 内也保留共享 wheel 构建输入。日常使用路径仍是源码 + uv 与 `deploy/benchmark` 本地 `up`；离线 wheelhouse、共同开发的 editable 安装和更新步骤见 [共用总首页打包](benchmark-hub.md)。Docker 构建有独立 Node 阶段，运行镜像无 Node/npm。

冻结查询复测沿用`benchmarks/query_reader_optimization.py`与`middle_page_optimization.py`及既有reference。发压干扰使用`benchmarks/observation.py --workbench --baseline <e54d5354快照> --output <新报告>`；原Grafana候选和所有guard保留，新增工作台有界HTTP请求轨迹。读库、浏览器渲染、模型服务容量与真实GPU/Trace诊断是不同验证范围。

本次实现、冻结数据复测、分发与部署验证及未通过项见 [验收记录](react-workbench-validation-2026-10-12.md)。Trace 全采样时间线覆盖需要真实 Tempo 查询后端；仅启动接收 OTLP 的 fixture 不满足该前置条件。

默认压测现场、请求证据与当前浏览器边界见 [2026-10-16 现场验证](workbench-scene-validation-2026-10-16.md)。过程曲线只展示已保存样本；首屏、稳定刷新与视图切换取消请求的并发观测分别记录，不将交互测试当作测量无干扰的证明。

真实 Tempo 覆盖已在 [2026-10-13 续查](react-workbench-followup-2026-10-13.md) 补齐。直接运行全采样 benchmark 可用 `--otlp-endpoint http://127.0.0.1:4318` 选择真实 OTLP 后端；时间线仍从 results 的默认 Tempo `http://127.0.0.1:3200` 查询。该参数只用于 benchmark 验证，实际 Run 继续使用既有 observation 配置。

[同页动态端到端验证](single-page-workbench-e2e-2026-10-13.md)覆盖用户授权的 Mock OpenAI、生产 CLI 与正式 SQLite/Parquet、页面启动/运行中刷新/比较/取消，以及真实 Tempo 客户端 Span。Turn/Attempt Trace 使用 Grafana 原生 `schemaVersion=1&panes` 状态，显式时间筛选写入 pane.range；没有已提交有效点的指标显示空状态和原不可用原因。
