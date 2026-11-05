# Windows SGLang / vLLM 验证与修复交付摘要

本稿汇总 2026-11-02 的真实服务验证及 2026-11-03 的代码交付范围。历史失败保留；后续成功不回填原 Run，也不代表所有场景、模型或性能门槛通过。原始 SQLite、Parquet、截图、工具原生报告和一次性诊断脚本保留在原验证工作区，不纳入版本库。

2026-11-05 的后续结论见文末 [后续状态](#2026-11-05-后续状态)。此前各节保留交付时点的结果与限制。

## 环境与代码修复

模型为 Qwen3.5-4B。先验证 SGLang，再验证 vLLM；冻结镜像分别为 `f832b5c39559`（SGLang 0.5.23，源码 `297e54fd`）和 `befccf0e7e40`（vLLM 0.32.0，源码 `5df63a7203cd`）。这是历史验证版本，不表示当前 latest 标签。

| 修复 | 最终行为 |
|---|---|
| Completions 合法零输出流误判 | 合法 choice/text、finish、完整 DONE 和既定 usage 校验通过后可以成功；仍无输出事件或首末输出时钟，缺失终态仍失败 |
| SGLang Rerank 数组解码 | 支持原生 `[{index, score}]` 及 Cohere/vLLM 对象；严格校验数量、唯一合法索引、有限且非递增分数，拒绝字段歧义；未报告 usage 保持未知 |
| 页面任务失败缺少子进程诊断 | 保存有界的结构化日志，由任务查询 API 提供；隐藏正文、凭据和异常消息；覆盖创建过程取消、磁盘失败、Windows 换行和后代持有输出管道 |
| Grafana 重建丢失临时路由 | 每次从不可变模板渲染 PUBLIC / INTERNAL 地址，结果查询与 allowlist 一致；A/B/C 同卷重建已验证 |
| 服务 Trace 证据误分类 | 只接受同 Trace 且关联客户端 Attempt 祖先链的 Span，去重并分别报告 SERVER、INTERNAL 和其他类型，不把 INTERNAL 改称 SERVER |
| GPU 显存单位 | 按服务原生 MiB 展示，不再次换算或伪装成十进制 MB |

measurement contract 升为 `standard-window-v14`，SQLite schema 仍为 22。合法完整零输出 Completions 进入成功人口，其缺少输出样本的指标仍不可用；既有计时公式、单位和窗口不变。旧契约（包括 v13）立即拒绝，不提供兼容读取或迁移。

Qwen3.5 中途 system 的限制属于当前模板兼容性边界。验证显式配置固定服务模板，保留原 23 条消息、15 个工具及顺序，客户端策略为 `off`。这是临时规避，不计工具 bug，也不自动应用到其他模型。见 [Qwen 模板说明](qwen-mid-system.md)。

## 七工具随机与共同数据集对照

工具为 perf-benchmark、GuideLLM、AISBench、EvalScope、vLLM bench、AIPerf、SGLang bench。随机场景固定 seed=42、目标输入 512 token；共同数据集为 GSM8K 前 16 道问题。每个服务测试两个场景、C1/C4、两轮，每组 16 个正式请求，输出上限 128、温度 0、自然 EOS、关闭 thinking。

SGLang 外部原轮 48 组中 40 组完成测量、8 组 GuideLLM 导入失败；适配当前 API 后另存 8 组成功补充结果。本工具页面 8 组全部 16 成功 / 0 失败。vLLM 外部 48 组和本工具页面 8 组完成测量。不能把 SGLang 后续补充称为原轮 56/56 通过。

以下是 GSM8K / C4 两轮各自原生均值的最小值至最大值，单位 ms；不是请求分布、置信区间或合并指标。

| 工具 | SGLang TTFT | vLLM TTFT | SGLang TPOT | vLLM TPOT |
|---|---:|---:|---:|---:|
| perf-benchmark | 150.850–168.936 | 146.925–154.849 | 15.336–15.346 | 15.564–15.649 |
| GuideLLM | 151.169–189.584 | 167.006–176.607 | 15.351–15.388 | 15.482–15.638 |
| AISBench | 137.900–177.000 | 125.500–137.000 | 15.400–15.600 | 15.500–15.600 |
| EvalScope | 129.790–148.830 | 117.970–152.570 | 15.370–15.550 | 15.500–15.510 |
| vLLM bench | 68.778–78.624 | 71.331–71.334 | 15.363–15.473 | 15.459–15.469 |
| AIPerf | 145.883–146.499 | 124.073–133.222 | 15.356–15.534 | 15.466–15.513 |
| SGLang bench | 133.370–174.070 | 142.543–147.874 | 15.362–15.591 | 15.485–15.501 |

各工具输出事件和吞吐窗口不同，观测开销也不一致。vLLM bench 的实际逐请求 prompt hash multiset 未知，没有完整 wire 捕获；组内前缀复用及 readiness 预热仍可能存在。小样本对照不能用于严格因果排名、稳态 P99 或 GPU 饱和能力结论。三次页面比较均保留 `difference_only / inconclusive`。

## Normalization 与缓存隔离

初轮 48 类 normalization 中，SGLang 有 43 个所选完整场景通过，vLLM 有 44 个；失败与 AgentX 仅根请求诊断另列。后续保持原输入和输出预算复验：

- 两引擎选中的 AgentX 完整图均为 2 Session / 44 Turn，44/44 HTTP 200；使用独立长上下文资源配置，不称原 32K 部署通过。
- 两引擎原 Messages 场景在显式服务模板规避后通过，原库存模板失败保留。
- Embedding / Rerank 分时加载已有专用模型，各执行原首行；生成模型没有对应 task 接口属于服务能力边界。不能声称 16 行全量或模型质量验收完成。
- SGLang qwen-bailian 新 Run 有输出并通过，未复现旧零输出分支；旧 Run 缺少 DONE 原件，唯一历史根因仍未知。

`cache_salt` 与 `first_turn_prefix` 的 `cross_cycle` 探针在两引擎均得到全零 cached_tokens；对照组可命中。表中的 `same_cycle` 探针复用同一遍历内的隔离标识，同轮重复输入仍可命中、跨轮更换标识；第一条之后出现缓存命中是该作用域的预期结果，不记为工具 bug。

## Observation 与仍未完成的验收

真实页面已覆盖任务下发、运行中与历史监控、正式数据查询和比较。服务/GPU/客户端数据及 Trace 的成功只适用于已取得证据的 Run；首期无样本、历史截断和采样缺口不补填为零或完整覆盖。

| 事项 | 当前结论与限制 |
|---|---|
| CPU 差异归因 | 同工具链 20 个固定请求数 case 完成，C1 方向混合；历史 C1 CPU 增加原因仍 unknown，不判为无回归或环境导致 |
| 严格性能门槛 | 开发机唯一一次原入口 2 项通过；专用机正式性能验收未完成，历史问题和 P99 保留 |
| HTTP pprof | API→HTTP→Alloy→Pyroscope→Grafana 有限集成通过；原始 44 样本、后端 33，排除阶段和全量保真未知 |
| Nsight CUDA | 真实 EngineCore/GPU/时间/CSV/页面及原件下载可追溯；`incomplete CUPTI events dropped:2`，总缺失量未知，不宣称无损或请求到 kernel 精确因果 |

历史最终普通回归为 3524 passed / 52 skipped / 2 deselected，`-W error`，无 warnings summary；该工作区还包含本次未交付的一次性 QA 测试，不能将其数量直接当成本 PR 的回归数量。

2026-11-03 独立交付分支的完整 `pytest -W error --cov --cov-config=tests/executor/coverage.ini` 为 **3484 passed / 56 skipped / 2 deselected**，Executor 语句与分支综合覆盖率 **93.58%**。同一数据取消全部行与分支排除后，17 个生产文件、0 行排除，综合覆盖率 **93.33%**，均高于 90% 门槛。Rust debug / release 各 **87** 项通过；fmt、Clippy `-D warnings`、修改 Python 文件的 Ruff、`uv lock --check`、`uv pip check` 和差异空白检查均通过。后代持有 stdout 的查询、淘汰与关闭路径还在 uvloop 下独立验证通过。

上述完整回归执行时基线为 `ad5bb36a`。交付前同步至 `699f8660`，上游只新增或修改六个独立 GuideLLM 基准脚本、文档与测试文件，与本次 43 个文件无交集；本次生产代码内容未变。同步后补跑受影响的 `tests/performance/test_guidellm_completion_shutdown.py`，**31 passed**，没有再次执行完整套件。

本次整合未重新启动真实模型负载或性能采样。真实服务与严格性能开关默认关闭，跳过项不算实测通过；前述真实服务结论来自已冻结的历史证据，专用机正式性能验收及高级观测完整性限制继续保留。

## 2026-11-05 后续状态

以下结论来自原验证工作区的 `benchmarks/reports/windows-serving-2026-11-03-followup/`。各轮原始结果及失败记录按原目录保留。

| 事项 | 后续结论与适用范围 | 原始结果位置 |
|---|---|---|
| 原门槛正式验收 | 2026-11-04 基线 `ad5bb36a`、候选版 `9ce75681` 按冻结顺序各执行原入口一次，两版均 2 passed。覆盖容器内回环 Chat Completions mock 的 C1 / C1000 门槛，P99 与历史失败保留。两个 BGE 服务和 DCGM 恢复后的健康及实际请求检查通过 | `performance-existing-images/formal-bge-20261104T133537Z/RESULT.md` |
| CPU 差异归因 | 完成旧版、新版及仅含 Completions 补丁的三份 Native 对照。同 SHA 对照的变化幅度大于部分跨版本差异，现有数据不足以归因到具体补丁或宿主因素，历史 Mac C1 差异原因仍为 unknown | `cpu-three-native-2026-11-05/RESULT.md` |
| HTTP pprof | 后续核查确认后端保存原始 44 样本 / 440 ms，其中 11 样本 / 110 ms 无函数栈，函数树显示 33 样本。存储数量差异已澄清，符号覆盖仍有限 | `FINAL_REPORT.md`、`pprof/` |
| 独立 Nsight 诊断 | 两条请求重采后，保留的 7,532 条 EngineCore kernel 中，7,356 条归入前向范围，176 条归入独立 `sample_tokens` 范围，两类之外或无法关联的行均为零。报告仍有 CUDA/NVTX 可能缺失告警，CUPTI 总丢失量为未知，保持 `null` | `nsight-enginecore-2026-11-05/20261105T034305Z/RESULT.md` |

平台的 Nsight 采集封装、摘要导入、查询 API 和专用面板已移除。CUDA 分析直接使用 `nsys` 和 Nsight Systems，原生报告、SQLite 与对照原件继续按历史诊断目录保存。当前操作见 [Observation 说明](observation.md#推理引擎接入与验证界限)。
