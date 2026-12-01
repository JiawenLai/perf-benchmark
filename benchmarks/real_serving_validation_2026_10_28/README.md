# 2026-10-28 真实 SGLang / vLLM 七工具验证

结果与问题归因统一从 [验证报告](RESULTS.md) 阅读；其中明确区分原始结果、修复复验、输出策略不等价、服务不支持及尚未完成的项目。

本目录复用既有跨工具适配器，固定同一批 prompt，串行执行 perf-benchmark、vLLM bench、EvalScope、AISBench、GuideLLM、AIPerf、SGLang 官方 serving benchmark。服务部署、normalization 全覆盖和 observation 检查由本次验证的其他入口负责。不得同时启动两个压测入口。

发测前的范围补充：旧实测为六工具，此前调研还包含 SGLang 原生 bench，因此本次在任何正式 case 开始前扩为七工具。SGLang 源码来自官方仓库 commit `cb55d77d37c5f982e75edfd7f4a016f6a6ad35a1`，不是 mini-sglang 或自写计时器。

原始56组完成后发现比较配置缺陷：GuideLLM 会把数据集输出长度隐式转为 `ignore_eos=true`，旧 adapter 未覆盖它。原生报告与正式指标不重写，可比性在 `comparability-audit.json` 中独立标为 `non_equivalent_output_policy`。当前 adapter 使用已有原生 `extras.body.ignore_eos=false`，实际配置到官方 formatter 的32条离线验证通过；双方固定 AB/BA 补充范围见 [预先计划](natural_eos_supplement_plan.json)，原始结果见 [SGLang](sglang_seven_tool_results.md) 与 [vLLM](vllm_seven_tool_results.md)。

## 固定条件

- 模型：远端实际部署的 `F:\models\Qwen3.5-4B`；必须先核对准确 tokenizer/config/template 文件。
- 2 个场景：生产 `dataset generate` 的随机输入，目标含 chat template 512 token；GSM8K 官方 test parquet 前 16 个原始 question，不附加答案、不截断。
- 每个 case 16 请求，最大输出 128 token，temperature=0，流式 chat。目标为自然 EOS，128 是上限，不能当作实际输出；旧 GuideLLM 原组的策略偏差如上，修正后的原生实际 `request_args` 必须另行核查为 `ignore_eos=false`。
- 七工具均通过原生请求扩展发送 `chat_template_kwargs: {enable_thinking: false}`；随机生成也使用同一模板选项。不能把 `reasoning_effort=none` 当作该选项的替代。
- 并发 1、4；各 2 次；第 2 次倒序工具顺序。七工具共 56 case、896 个计入各工具测量的请求/引擎。vLLM 原生 benchmark 还可能发出 1 个 readiness probe/case，原生报告不计入该请求。SGLang 官方 bench 设置 `warmup-requests=0`，不额外发 warmup。
- 不做实时客户端 C1000 性能校准。该矩阵验证功能和低并发行为，不能证明 GPU 饱和能力或稳定 p99。
- 需在每个引擎报告 `--cache-policy` 中记录实际 cache 配置与状态；倒序工具顺序不能消除前缀缓存、GPU 温度或后台负载差异。
- perf-benchmark comparison 关闭 observation；监控能力另开独立验证，避免混淆负载。
- 目标主机显式加入 `NO_PROXY`，预检的 urllib 禁用代理，不输出代理凭据。

## 准备

依赖环境在 `.scratch/real-serving-2026-10-28/env/{guidellm,aiperf,evalscope,aisbench,sglang}-env`，不修改项目锁文件。vLLM 客户端复用 GuideLLM 环境。旧六工具源码在 `/Users/zcw/Desktop/workspace/`；源码 snapshot 没有 Git 元数据时，原适配器使用内容哈希记录来源，不冒充新版本。SGLang 官方源码稀疏 checkout 在 `.scratch/real-serving-2026-10-28/sglang-source`；独立环境不安装或导入 torch，完整执行官方 benchmark/dataset/HTTP/network 代码，仅跳过 package initializer 与无关 GPU disaggregation 模块导入，所需常量从同版本源码提取并记录来源。官方 `openai` dataset 保留输入顺序和每条扩展字段，未使用会 shuffle/filter 的 custom/sharegpt loader。

准确远端 tokenizer 副本到位后，使用新的输出目录运行：

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/compare.py prepare \
  --tokenizer /absolute/path/to/remote-tokenizer-copy \
  --output .scratch/real-serving-2026-10-28/inputs-thinking-off
```

`prepare` 不向推理服务发请求。manifest 保存 recipe、数据来源与 SHA256、每条实际文本 token 数及 tokenizer 文件哈希。`inputs/` 和 `inputs-exact/` 是准备尝试；正式运行应使用精确副本并关闭 thinking 的 `inputs-thinking-off/`。

## 执行

先 SGLang，再换 vLLM。服务应先通过独立流式推理 smoke。以下 model ID 与 cache 条件必须替换为部署记录的真实值。

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/compare.py run \
  --engine sglang \
  --base-url http://100.113.93.11:30000/v1 \
  --model ACTUAL_SERVED_MODEL_ID \
  --tokenizer /absolute/path/to/remote-tokenizer-copy \
  --inputs .scratch/real-serving-2026-10-28/inputs-thinking-off \
  --output benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools \
  --cache-policy 'ACTUAL_OBSERVED_CACHE_CONFIGURATION_AND_STATE'
```

`preflight` 子命令使用相同参数，仅执行 `/v1/models`、hash、输入数量及环境存在性检查；不发推理请求。正式 `run` 必须使用全新结果目录。失败 case 和缺失 native report 原样保留；超时终止整个进程组并停止矩阵，避免遗留后台请求污染下一个工具。

### 通过推理代理对照 AISBench 指标

如果客户端通过代理发模型请求、vLLM 在另一个端口提供缓存计数器，可以分别指定两个地址。下面的例子假设推理代理监听本机 8000 端口，vLLM 的 Prometheus 端点监听 9000 端口。请按实际部署替换地址、模型和缓存状态。

```bash
.venv/bin/python benchmarks/real_serving_validation_2026_10_28/compare.py run \
  --tools ours --engine vllm --workloads random --concurrencies 1 --repetitions 1 \
  --base-url http://127.0.0.1:8000/v1 --model ACTUAL_SERVED_MODEL_ID \
  --tokenizer /absolute/path/to/remote-tokenizer-copy \
  --inputs .scratch/real-serving-2026-10-28/inputs-thinking-off \
  --output .scratch/real-serving-2026-10-28/vllm-aisbench-reference \
  --cache-policy 'ACTUAL_OBSERVED_CACHE_CONFIGURATION_AND_STATE' \
  --aisbench-reference --prefix-cache-metrics-url http://127.0.0.1:9000/metrics
```

两个选项可以独立使用，都只对 `ours`（perf-benchmark）生效。加上 `--aisbench-reference` 后，每个 Trial 的结果会额外保存 `aisbench_total` 和 `aisbench_stable` 两个统计窗口，跨工具对比仍取 `overall`。加上 `--prefix-cache-metrics-url` 后，perf-benchmark 从给定地址读取前缀缓存计数器，模型发现和推理请求继续走 `--base-url`。监控地址应是完整的 HTTP(S) URL，不含凭据、查询参数或片段。

## 读取结果

离线 `finalize.py` 后审必须显式提供 `--source-patch` 指向本轮实际测试过的源码快照，不从引擎名猜测。原七工具与修正后的双工具补充使用不同快照，不能把旧 SGLang/vLLM 开跑文件借用为新补充来源。

`report.json` 保留每个 case 独立条目，不合并重复 Trial。`process_status` 记录退出结果；`measurement_status` 独立检查原生提交/成功/失败数、额外 incomplete/cancelled、必需指标和原生结果文件。缺失计数或指标为 indeterminate，失败或请求不足不能标为 passed。SGLang bench 的 `metric_integrity.input_tokens.status` 为 `dual_sourced` 时，官方 `total_input_tokens`、逐请求 usage 和关闭 thinking 的模板合计同时保留；这个已知分叉本身不把 case 标成 indeterminate，也不把三个数写成同一个。`normalized_view` 是派生视图；`native_result_sources` 单独保存原生文件路径、大小和 SHA256。未导出的 incomplete/cancelled 不补零；完整成功必须由原生 submitted=succeeded=16、failed=0 建立，原生额外终态计数若导出则还需为零。

每个 case 保存 stdout、stderr、工具自己的命令与原生结果；perf-benchmark 使用 SQLiteResultReader 的 `overall` Trial 正式指标，保留 SQLite/Parquet。SGLang 原始 JSONL 与原始 RequestFuncOutput 对象均保留；每请求对象只在原生请求结束后追加引用，模板计数、hash、序列化均在正式 benchmark 计时外进行。

不同工具的同名字段仍可能不同：vLLM 的 TTFT 可接受 role-only frame；perf-benchmark 的 TTFT 按输出事件契约；GuideLLM TPOT 为 token 加权，且其输出吞吐使用内部 token timeline，不能当作其他工具的 total-tokens / 完整测量窗口。AIPerf/EvalScope/AISBench 的事件边界、百分位算法和统计分母以各自原始报告及适配器定义为准。缺失和 unavailable 不补零，不用诊断指标替代正式结果。
