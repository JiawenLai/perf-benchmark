# Ollama 六工具实测：随机 1K 输入、256 输出、并发 1/2/4/8

实际完成 24/24 组，失败 0 组；完成组中 24 组的服务 usage 总量与 1K/256 目标一致。下表保留各工具原生统计，不把不同时间运行的服务延迟强行调整成一致。

Git 保留本报告、[精简结果摘要](evidence/ollama-six-tool-1k-256-2026-10-13.json)和重跑代码；原始日志、SQLite / Parquet、工具原生报告及完整运行目录只保留在本地。本文指向 `benchmarks/reports/` 的原始证据链接仅在拥有对应本地文件时可访问，重新运行可生成新的原始证据。

## 实测条件

模型 `qwen3.5:0.8b`，OpenAI-compatible Chat endpoint `http://127.0.0.1:11434/v1/chat/completions`。每组 8 个请求，使用同一组 8 条随机且互不相同的文本，seed `20261013`。各组依次运行，组内采用指定并发；没有让六个工具同时争抢服务。

这里 1K 指服务端 `usage.prompt_tokens=1024`：正文实际 tokenizer 长度为 `[1012, 1012, 1012, 1012, 1012, 1012, 1012, 1012]`，加上校准得到的 12 个 Chat 模板 token。输出请求上限为 256 token，统计总量使用实际服务 usage；不会把请求上限充当实际输出数。工作集 SHA-256：`0ff0af582844882143660db0cb58d5615c39619e803c6fa1a9863dd3de123598`。文本包含要求连续生成长编号列表的指令，以实际检验 256 输出目标。

共同请求参数是 `max_tokens:256`、`temperature:0`、`reasoning_effort:'none'`、`stream:true`、`stream_options.include_usage:true`。原始 Hello/32 示例用于服务探测；正式对照关闭思考，以避免 reasoning-only 输出改变首 token 与正文计时口径。Ollama 对 `max_completion_tokens` 的支持情况和探测证据以运行环境记录为准；正式请求显式使用 `max_tokens`。

工作集：[prompts.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json>)；校准：[calibration.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/calibration.json>)；条件及哈希：[workload-manifest.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/workload-manifest.json>)。

部署模型 digest：`de63045f29755d4721c09d54c9b45c2dadb644f4fd7d604d4cac90d96049971c`；量化 `Q8_0`。该本地标签的 parent_model 为 `qwen35-validation-20260930:0.8b-stock-q8_0-q8draft2`，实际家族 `qwen35`、参数量 `752.39M`，部署模板为 `{{ .Prompt }}`；这些结果对应当前自定义模型标签。Tokenizer 使用 [Qwen/Qwen3.5-0.8B 固定版本](https://huggingface.co/Qwen/Qwen3.5-0.8B/tree/2fc06364715b967f1860aea9cf38778875588b17)，revision `2fc06364715b967f1860aea9cf38778875588b17`。完整词表、added tokens、merges 与部署 GGUF 的验证记录见 [tokenizer-manifest.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/metadata/tokenizer-manifest.json>)。客户端正文编码不包含服务端 Chat 模板，正式 token 总量仍以服务 usage 为准。

服务容器、版本、CPU/GPU 及环境变量的实际记录：[backend-manifest.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/metadata/backend-manifest.json>)。

```json
{
  "captured_at": "2026-10-13T11:30:35.749701+00:00",
  "endpoint": "http://127.0.0.1:11434/v1",
  "model": "qwen3.5:0.8b",
  "ollama_version": "0.32.1",
  "container_id": "35b8269c439ef6b51f7b2d0b6a8ac9a5e0899b38c06b0012e780c8dee5862fc2",
  "container_name": "/perf-benchmark-e2e-ollama",
  "image_tag": "ollama/ollama:latest",
  "image_id": "sha256:2908a86bc44448246ce1ecf2adc3590af5b1d826c932f946d2c1cbe3464e3d83",
  "started_at": "2026-10-13T10:11:19.380733878Z",
  "environment": [
    "OLLAMA_NUM_GPU=0",
    "OLLAMA_KEEP_ALIVE=0",
    "OLLAMA_MAX_LOADED_MODELS=1",
    "OLLAMA_MAX_TRANSFER_STREAMS=1",
    "OLLAMA_HOST=0.0.0.0:11434"
  ],
  "cpu_limit_nano": 0,
  "memory_limit_bytes": 0,
  "container_configuration_changed_by_this_test": false,
  "initial_preflight_summaries": [
    {
      "request": {
        "model": "qwen3.5:0.8b",
        "messages": [
          {
            "role": "user",
            "content": "Hello"
          }
        ],
        "max_tokens": 32,
        "stream": true,
        "stream_options": {
          "include_usage": true
        }
      },
      "status": 200,
      "usage": {
        "prompt_tokens": 11,
        "completion_tokens": 32,
        "total_tokens": 43
      },
      "content_characters": 0,
      "reasoning_characters": 137,
      "finish_reason": "length",
      "source": "earlier live diagnostic; summarized, not a persisted raw-response capture"
    },
    {
      "request_parameters": {
        "max_tokens": 32,
        "temperature": 0,
        "reasoning_effort": "none"
      },
      "prompt": "Hello",
      "usage": {
        "prompt_tokens": 13,
        "completion_tokens": 12,
        "total_tokens": 25
      },
      "content": "Hello! How can I help you today? 😊",
      "reasoning_characters": 0,
      "wall_ms": 3505,
      "source": "earlier live diagnostic; summarized, not a benchmark metric"
    },
    {
      "request_parameters": {
        "max_completion_tokens": 1,
        "temperature": 0,
        "reasoning_effort": "none"
      },
      "prompt": "Hello",
      "usage": {
        "prompt_tokens": 13,
        "completion_tokens": 12,
        "total_tokens": 25
      },
      "finish_reason": "stop",
      "wall_ms": 2722,
      "conclusion": "max_completion_tokens did not constrain this deployed endpoint",
      "source": "earlier live diagnostic; summarized, not a benchmark metric"
    }
  ]
}
```

工具源码身份见 [tool-source-manifest.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/metadata/tool-source-manifest.json>)，包含项目 GitHub 地址、可用的 Git HEAD、工作区状态及内容哈希。EvalScope/AISBench 的入口、HTTP 和指标文件哈希是实测结束后的本地快照；其余工具逐次启动的源码身份保存在 command.json。实测没有修改上游源码，Git HEAD 不能代表未提交文件的内容。

| 工具 | 项目 | 本地 HEAD | 已跟踪改动数 | 另存关键文件哈希数 |
| --- | --- | --- | --- | --- |
| EvalScope | [GitHub](https://github.com/modelscope/evalscope) | 0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95 | 1 | 9 |
| AISBench | [GitHub](https://github.com/aisbench/benchmark) | 0317fdeec7d0fe186657e9d843cb4a6a860731ca | 0 | 11 |
| GuideLLM | [GitHub](https://github.com/vllm-project/guidellm) | 源码快照无 Git HEAD | 不可用 | 0 |
| AIPerf | [GitHub](https://github.com/ai-dynamo/aiperf) | 源码快照无 Git HEAD | 不可用 | 0 |
| vLLM | [GitHub](https://github.com/vllm-project/vllm) | 源码快照无 Git HEAD | 不可用 | 0 |

保存的实际运行时间范围：`2026-10-13T11:12:14.064252+00:00` 至 `2026-10-13T12:07:07.042246+00:00`，均按 manifest 原始时区表示。

## 并发 1 的结果

吞吐、计数与原生统计窗口：

每请求输入/输出来自逐条服务 usage 核验；token 总量是本组已记录请求的合计。完整8条请求即输入1024×8=8192、输出256×8=2048，单条请求仍为1K/256。

| 工具 | 状态 | 提交 | 成功 | 失败 | 每请求输入 token | 每请求输出 token | 输入 token 总量 | 输出 token 总量 | 窗口秒 | 请求/s | 输出 token/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 86.362 | 0.092600 | 23.714 |
| vLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 91.888 | 0.087062 | 22.288 |
| GuideLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 100.534 | 0.079575 | 22.213 |
| AIPerf | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 112.549 | 0.071015 | 18.180 |
| AISBench | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 97.422 | 0.082100 | 21.022 |
| perf-benchmark | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 106.016 | 0.075460 | 19.318 |

延迟单位全部为毫秒；P99 保留原生分位数算法，8 个请求不能形成稳定的尾延迟估计。

| 工具 | TTFT mean | TTFT P99 | TPOT mean | TPOT P99 | ITL mean | ITL P99 | E2E mean | E2E P99 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | 4969.760 | 5992.710 | 22.840 | 25.060 | 25.900 | 83.870 | 10794.700 | 12380.000 |
| vLLM | 5655.763 | 8039.182 | 22.861 | 24.494 | 25.924 | 75.784 | 11485.329 | 13867.761 |
| GuideLLM | 5920.168 | 8333.902 | 26.029 | 29.799 | 不可用 | 不可用 | 12564.045 | 15952.375 |
| AIPerf | 7196.439 | 9625.073 | 26.899 | 31.517 | 30.639 | 91.432 | 14055.778 | 16853.259 |
| AISBench | 5996.800 | 8232.100 | 24.200 | 28.400 | 27.300 | 93.800 | 12173.800 | 15479.000 |
| perf-benchmark | 5943.338 | 7001.976 | 28.595 | 32.424 | 32.571 | 105.726 | 13241.361 | 14471.638 |

与各有效参照工具的实际均值差异：`(我们 / 参照 - 1) × 100%`。吞吐正值表示我们读到的吞吐更高，延迟正值表示我们读到的延迟更长；全部有效参照均列出，不挑最近结果。

| 参照 | 请求/s 差异 | 输出 token/s 差异 | TTFT 差异 | E2E 差异 | TPOT 差异 | 口径说明 |
| --- | --- | --- | --- | --- | --- | --- |
| EvalScope | -18.51% | -18.54% | +19.59% | +22.67% | +25.20% | 首 qualifying chunk/usage 收尾与我们存在解析边界差异 |
| vLLM | -13.33% | -13.33% | +5.08% | +15.29% | +25.08% | 首 choices/末 content-or-usage；我们完整收尾，TPOT 末点略不同 |
| GuideLLM | -5.17% | -13.03% | +0.39% | +5.39% | +9.86% | 输出吞吐是原生 token 时间线均值，此列仅数值差异、不进入范围；TPOT token 加权，本次每请求256 token |
| AIPerf | +6.26% | +6.26% | -17.41% | -5.84% | +6.30% | E2E 采用我们 time_to_last_output 与其 last-content 端点对齐；TPOT first-chunk token 分母语义保留 |
| AISBench | -8.09% | -8.11% | -0.89% | +8.77% | +18.16% | 首响应事件、完整响应计时；最终空内容/usage 可能影响原生事件间隔 |

| 指标 | 数值参照数量（见口径限制） | 实际相对差异范围 |
| --- | --- | --- |
| 请求吞吐 | 5 | -18.51% 至 +6.26% |
| 输出吞吐 | 4 | -18.54% 至 +6.26% |
| TTFT | 5 | -17.41% 至 +19.59% |
| E2E | 5 | -5.84% 至 +22.67% |
| TPOT | 5 | +6.30% 至 +25.20% |

范围保留上述计时边界限制；未设置或宣称跨真实服务延迟 5% 一致门槛。这些单次运行的实际差异应与请求计数、usage 严格一致和独立事实公式核验分开判断。

- EvalScope：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/harness-command.json>)。
- vLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1/harness-command.json>)。
- GuideLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/harness-command.json>)。
- AIPerf：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/harness-command.json>)。
- AISBench：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/harness-command.json>)。
- perf-benchmark：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/harness-command.json>)。

## 并发 2 的结果

吞吐、计数与原生统计窗口：

每请求输入/输出来自逐条服务 usage 核验；token 总量是本组已记录请求的合计。完整8条请求即输入1024×8=8192、输出256×8=2048，单条请求仍为1K/256。

| 工具 | 状态 | 提交 | 成功 | 失败 | 每请求输入 token | 每请求输出 token | 输入 token 总量 | 输出 token 总量 | 窗口秒 | 请求/s | 输出 token/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 97.105 | 0.082400 | 21.091 |
| vLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 95.294 | 0.083951 | 21.491 |
| GuideLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 94.947 | 0.084257 | 23.631 |
| AIPerf | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 114.905 | 0.069602 | 17.818 |
| AISBench | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 93.378 | 0.085700 | 21.932 |
| perf-benchmark | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 95.744 | 0.083556 | 21.390 |

延迟单位全部为毫秒；P99 保留原生分位数算法，8 个请求不能形成稳定的尾延迟估计。

| 工具 | TTFT mean | TTFT P99 | TPOT mean | TPOT P99 | ITL mean | ITL P99 | E2E mean | E2E P99 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | 15550.500 | 23937.660 | 29.680 | 35.760 | 33.650 | 108.970 | 23118.200 | 32460.000 |
| vLLM | 14570.640 | 17624.572 | 31.575 | 37.578 | 35.804 | 140.551 | 22622.157 | 26686.455 |
| GuideLLM | 14640.458 | 23134.363 | 30.974 | 44.247 | 不可用 | 不可用 | 22547.796 | 31804.632 |
| AIPerf | 18347.185 | 27088.451 | 36.148 | 47.303 | 41.174 | 148.807 | 27565.048 | 37067.722 |
| AISBench | 14707.300 | 24842.900 | 29.400 | 43.500 | 33.200 | 126.000 | 22199.900 | 32967.000 |
| perf-benchmark | 15108.930 | 20445.744 | 30.149 | 40.073 | 34.341 | 125.490 | 22802.946 | 28653.598 |

与各有效参照工具的实际均值差异：`(我们 / 参照 - 1) × 100%`。吞吐正值表示我们读到的吞吐更高，延迟正值表示我们读到的延迟更长；全部有效参照均列出，不挑最近结果。

| 参照 | 请求/s 差异 | 输出 token/s 差异 | TTFT 差异 | E2E 差异 | TPOT 差异 | 口径说明 |
| --- | --- | --- | --- | --- | --- | --- |
| EvalScope | +1.40% | +1.42% | -2.84% | -1.36% | +1.58% | 首 qualifying chunk/usage 收尾与我们存在解析边界差异 |
| vLLM | -0.47% | -0.47% | +3.69% | +0.80% | -4.51% | 首 choices/末 content-or-usage；我们完整收尾，TPOT 末点略不同 |
| GuideLLM | -0.83% | -9.48% | +3.20% | +1.13% | -2.66% | 输出吞吐是原生 token 时间线均值，此列仅数值差异、不进入范围；TPOT token 加权，本次每请求256 token |
| AIPerf | +20.05% | +20.05% | -17.65% | -17.30% | -16.60% | E2E 采用我们 time_to_last_output 与其 last-content 端点对齐；TPOT first-chunk token 分母语义保留 |
| AISBench | -2.50% | -2.47% | +2.73% | +2.72% | +2.55% | 首响应事件、完整响应计时；最终空内容/usage 可能影响原生事件间隔 |

| 指标 | 数值参照数量（见口径限制） | 实际相对差异范围 |
| --- | --- | --- |
| 请求吞吐 | 5 | -2.50% 至 +20.05% |
| 输出吞吐 | 4 | -2.47% 至 +20.05% |
| TTFT | 5 | -17.65% 至 +3.69% |
| E2E | 5 | -17.30% 至 +2.72% |
| TPOT | 5 | -16.60% 至 +2.55% |

范围保留上述计时边界限制；未设置或宣称跨真实服务延迟 5% 一致门槛。这些单次运行的实际差异应与请求计数、usage 严格一致和独立事实公式核验分开判断。

- EvalScope：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2-attempt2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2-attempt2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2-attempt2/harness-command.json>)。
- vLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c2/harness-command.json>)。
- GuideLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2-attempt2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2-attempt2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2-attempt2/harness-command.json>)。
- AIPerf：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c2/harness-command.json>)。
- AISBench：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c2/harness-command.json>)。
- perf-benchmark：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/harness-command.json>)。

## 并发 4 的结果

吞吐、计数与原生统计窗口：

每请求输入/输出来自逐条服务 usage 核验；token 总量是本组已记录请求的合计。完整8条请求即输入1024×8=8192、输出256×8=2048，单条请求仍为1K/256。

| 工具 | 状态 | 提交 | 成功 | 失败 | 每请求输入 token | 每请求输出 token | 输入 token 总量 | 输出 token 总量 | 窗口秒 | 请求/s | 输出 token/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 99.858 | 0.080100 | 20.509 |
| vLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 89.582 | 0.089304 | 22.862 |
| GuideLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 96.253 | 0.083114 | 23.282 |
| AIPerf | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 104.645 | 0.076445 | 19.570 |
| AISBench | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 97.838 | 0.081800 | 20.933 |
| perf-benchmark | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 93.060 | 0.085966 | 22.007 |

延迟单位全部为毫秒；P99 保留原生分位数算法，8 个请求不能形成稳定的尾延迟估计。

| 工具 | TTFT mean | TTFT P99 | TPOT mean | TPOT P99 | ITL mean | ITL P99 | E2E mean | E2E P99 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | 34174.470 | 49481.890 | 32.370 | 40.170 | 36.710 | 134.470 | 42428.700 | 59480.000 |
| vLLM | 29998.466 | 39748.376 | 29.210 | 38.155 | 33.123 | 107.324 | 37446.994 | 49377.055 |
| GuideLLM | 31603.144 | 44381.269 | 31.369 | 42.182 | 不可用 | 不可用 | 39610.882 | 51491.923 |
| AIPerf | 36941.921 | 56334.257 | 31.664 | 39.457 | 36.066 | 104.723 | 45016.145 | 65093.414 |
| AISBench | 33660.400 | 48993.300 | 30.400 | 37.900 | 34.300 | 118.000 | 41417.300 | 56678.400 |
| perf-benchmark | 30313.431 | 41197.185 | 29.630 | 36.843 | 33.750 | 117.226 | 37876.793 | 48331.043 |

与各有效参照工具的实际均值差异：`(我们 / 参照 - 1) × 100%`。吞吐正值表示我们读到的吞吐更高，延迟正值表示我们读到的延迟更长；全部有效参照均列出，不挑最近结果。

| 参照 | 请求/s 差异 | 输出 token/s 差异 | TTFT 差异 | E2E 差异 | TPOT 差异 | 口径说明 |
| --- | --- | --- | --- | --- | --- | --- |
| EvalScope | +7.32% | +7.31% | -11.30% | -10.73% | -8.46% | 首 qualifying chunk/usage 收尾与我们存在解析边界差异 |
| vLLM | -3.74% | -3.74% | +1.05% | +1.15% | +1.44% | 首 choices/末 content-or-usage；我们完整收尾，TPOT 末点略不同 |
| GuideLLM | +3.43% | -5.47% | -4.08% | -4.38% | -5.54% | 输出吞吐是原生 token 时间线均值，此列仅数值差异、不进入范围；TPOT token 加权，本次每请求256 token |
| AIPerf | +12.45% | +12.45% | -17.94% | -15.88% | -6.42% | E2E 采用我们 time_to_last_output 与其 last-content 端点对齐；TPOT first-chunk token 分母语义保留 |
| AISBench | +5.09% | +5.13% | -9.94% | -8.55% | -2.53% | 首响应事件、完整响应计时；最终空内容/usage 可能影响原生事件间隔 |

| 指标 | 数值参照数量（见口径限制） | 实际相对差异范围 |
| --- | --- | --- |
| 请求吞吐 | 5 | -3.74% 至 +12.45% |
| 输出吞吐 | 4 | -3.74% 至 +12.45% |
| TTFT | 5 | -17.94% 至 +1.05% |
| E2E | 5 | -15.88% 至 +1.15% |
| TPOT | 5 | -8.46% 至 +1.44% |

范围保留上述计时边界限制；未设置或宣称跨真实服务延迟 5% 一致门槛。这些单次运行的实际差异应与请求计数、usage 严格一致和独立事实公式核验分开判断。

- EvalScope：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c4/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c4/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c4/harness-command.json>)。
- vLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c4/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c4/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c4/harness-command.json>)。
- GuideLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4-attempt2/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4-attempt2/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4-attempt2/harness-command.json>)。
- AIPerf：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c4/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c4/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c4/harness-command.json>)。
- AISBench：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c4/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c4/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c4/harness-command.json>)。
- perf-benchmark：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/harness-command.json>)。

## 并发 8 的结果

吞吐、计数与原生统计窗口：

每请求输入/输出来自逐条服务 usage 核验；token 总量是本组已记录请求的合计。完整8条请求即输入1024×8=8192、输出256×8=2048，单条请求仍为1K/256。

| 工具 | 状态 | 提交 | 成功 | 失败 | 每请求输入 token | 每请求输出 token | 输入 token 总量 | 输出 token 总量 | 窗口秒 | 请求/s | 输出 token/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 93.603 | 0.085500 | 21.880 |
| vLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 92.307 | 0.086667 | 22.187 |
| GuideLLM | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 98.126 | 0.081528 | 23.158 |
| AIPerf | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 100.369 | 0.079681 | 20.398 |
| AISBench | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 107.573 | 0.074400 | 19.038 |
| perf-benchmark | completed | 8 | 8 | 0 | 1024 | 256 | 8192 | 2048 | 94.602 | 0.084565 | 21.649 |

延迟单位全部为毫秒；P99 保留原生分位数算法，8 个请求不能形成稳定的尾延迟估计。

| 工具 | TTFT mean | TTFT P99 | TPOT mean | TPOT P99 | ITL mean | ITL P99 | E2E mean | E2E P99 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EvalScope | 49901.340 | 86573.820 | 30.050 | 38.530 | 34.080 | 122.110 | 57564.000 | 93600.000 |
| vLLM | 48426.048 | 84452.569 | 29.255 | 31.931 | 33.174 | 103.040 | 55886.047 | 91590.204 |
| GuideLLM | 51747.671 | 91660.507 | 31.471 | 36.842 | 不可用 | 不可用 | 59781.899 | 98069.801 |
| AIPerf | 53697.132 | 91684.991 | 31.265 | 38.753 | 35.612 | 122.548 | 61669.662 | 99567.866 |
| AISBench | 58652.300 | 100268.100 | 33.700 | 44.100 | 38.000 | 160.900 | 67239.700 | 106831.300 |
| perf-benchmark | 49866.114 | 87613.942 | 29.868 | 36.620 | 34.021 | 112.657 | 57490.098 | 94581.627 |

与各有效参照工具的实际均值差异：`(我们 / 参照 - 1) × 100%`。吞吐正值表示我们读到的吞吐更高，延迟正值表示我们读到的延迟更长；全部有效参照均列出，不挑最近结果。

| 参照 | 请求/s 差异 | 输出 token/s 差异 | TTFT 差异 | E2E 差异 | TPOT 差异 | 口径说明 |
| --- | --- | --- | --- | --- | --- | --- |
| EvalScope | -1.09% | -1.06% | -0.07% | -0.13% | -0.60% | 首 qualifying chunk/usage 收尾与我们存在解析边界差异 |
| vLLM | -2.43% | -2.43% | +2.97% | +2.87% | +2.10% | 首 choices/末 content-or-usage；我们完整收尾，TPOT 末点略不同 |
| GuideLLM | +3.73% | -6.52% | -3.64% | -3.83% | -5.09% | 输出吞吐是原生 token 时间线均值，此列仅数值差异、不进入范围；TPOT token 加权，本次每请求256 token |
| AIPerf | +6.13% | +6.13% | -7.13% | -6.79% | -4.47% | E2E 采用我们 time_to_last_output 与其 last-content 端点对齐；TPOT first-chunk token 分母语义保留 |
| AISBench | +13.66% | +13.71% | -14.98% | -14.50% | -11.37% | 首响应事件、完整响应计时；最终空内容/usage 可能影响原生事件间隔 |

| 指标 | 数值参照数量（见口径限制） | 实际相对差异范围 |
| --- | --- | --- |
| 请求吞吐 | 5 | -2.43% 至 +13.66% |
| 输出吞吐 | 4 | -2.43% 至 +13.71% |
| TTFT | 5 | -14.98% 至 +2.97% |
| E2E | 5 | -14.50% 至 +2.87% |
| TPOT | 5 | -11.37% 至 +2.10% |

范围保留上述计时边界限制；未设置或宣称跨真实服务延迟 5% 一致门槛。这些单次运行的实际差异应与请求计数、usage 严格一致和独立事实公式核验分开判断。

- EvalScope：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c8/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c8/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c8/harness-command.json>)。
- vLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c8/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c8/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c8/harness-command.json>)。
- GuideLLM：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c8/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c8/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c8/harness-command.json>)。
- AIPerf：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c8/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c8/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c8/harness-command.json>)。
- AISBench：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c8/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c8/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c8/harness-command.json>)。
- perf-benchmark：[实际运行记录](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/run-manifest.json>)、[原生结果及单位映射](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/normalized.json>)、[执行 argv](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/harness-command.json>)。

## 指标口径与准确性核验

请求数、成功/失败数、实际 usage 是严格计数对照。TTFT/TPOT/ITL/E2E 的绝对值来自不同时间的真实服务运行，可能受模型加载、排队、CPU 调度、缓存及服务输出波动影响，本次未逐项归因；本次没有同步时钟下相同响应的确定性 oracle，因此仅凭跨工具相近或不同的延迟，不能判定某个工具计时正确或错误。

perf-benchmark E2E 截止完整响应收尾；AIPerf 截止最后非空输出，vLLM Chat 的 E2EL 截止最后解析到的内容或 usage，GuideLLM 是 request_end-request_start。EvalScope/AISBench 的首事件及流间隔仍按各自解析规则。部署配置含 draft_num_predict=2，实测输出事件数与256 token不等；事件可包含多个 token，具体成因未通过服务内部 trace 验证。ITL 是事件间隔，不能当成逐 token 间隔。

GuideLLM 的 output_tokens_per_second 是其原生 token 时间线速率分布均值，未导出精确时间线端点；不能直接用 token 总量 / 表中整体窗口代替它。GuideLLM 未导出可比的 pooled 内容事件 ITL，表中明确为不可用。我们使用离散分位数及样本标准差；部分工具使用线性分位数/总体标准差，P99 不强制一致。

逐请求 usage 核验同时要求每组 8 条、每条输入1024/输出256、逐行合计等于原生报告总量；不只验证8192/2048汇总值。下面列出读取到的逐请求最小/最大值、异常行数及来源边界。

| 并发 | 工具 | 逐请求行数 | 输入 min/max | 输出 min/max | 异常行数 | 来源 | 来源 SHA-256 | 证据边界 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | EvalScope | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/native_request_facts.json>) | a3fd0912d130db12aa91914fc732a319f503732db32c58effc7c374168284785 | 原生 SQLite 逐请求 usage 导出；未保存原始 SSE |
| 1 | vLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1/request_outputs.json>) | 9d39224ae0bfec80d641f602987586afdeb10918a724490f623c619e934cb46f | 原生 RequestFuncOutput；Chat transport 收到 usage 时覆盖 prompt_len/output_tokens，readiness 单独排除；未保存原始 SSE |
| 1 | GuideLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/benchmarks.json>) | 11a4ffe9b3228c745e4b6ca9aac92a1684251a96fdeb631884bad93f516a6ebf | 原生请求对象 input/output_metrics，formatter 优先解析 server usage；未保存原始 SSE |
| 1 | AIPerf | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/artifacts/profile_export_raw.jsonl>) | 4c966bd2e3f6d94a9b32ead3df342bfc682f776d1517bb06428268441606133c | 保存的原始 SSE 最终 usage；没有以本地 tokenizer 或上限替代 |
| 1 | AISBench | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/native/20261013_192217/performances/mock-chat/fixed-prompt_details.jsonl>) | 812475095ff02ed89b0dbe690afa39f9a6a3f828a7d4b0cfa70d2d6174f0b228 | 原生逐请求 details token 字段；mock-chat/fixed-prompt 仅为结果分组标签 |
| 1 | perf-benchmark | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/per-request.json>) | 08625dc04ff4065f4165873f0a73c602ea44b7d43f2bb56279a6b1c3aa5c5d71 | 正式 SQLite/ResultReader 逐 Turn 服务 usage，另做独立事实复算 |
| 2 | EvalScope | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2-attempt2/native_request_facts.json>) | fa886d1c627fdf72105641ce619a86a9ae9a444723477a228e0595a4dc020b4a | 原生 SQLite 逐请求 usage 导出；未保存原始 SSE |
| 2 | vLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c2/request_outputs.json>) | 5f663b684827b4c5e9d5f7d13bba01980484241c83cfde7aee98a04f266bad5c | 原生 RequestFuncOutput；Chat transport 收到 usage 时覆盖 prompt_len/output_tokens，readiness 单独排除；未保存原始 SSE |
| 2 | GuideLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2-attempt2/benchmarks.json>) | d277d8ef7044f06d9d3d244f5052026175c4e91c169e725bbbbc245f4d882895 | 原生请求对象 input/output_metrics，formatter 优先解析 server usage；未保存原始 SSE |
| 2 | AIPerf | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c2/artifacts/profile_export_raw.jsonl>) | 8ddbe104dbc9372e773aa073ff1dee4536ec9faea99b9be41257b12343148a47 | 保存的原始 SSE 最终 usage；没有以本地 tokenizer 或上限替代 |
| 2 | AISBench | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c2/native/20261013_193119/performances/mock-chat/fixed-prompt_details.jsonl>) | 4199c6bce2af40f0fa4559f94dae4af54e5f94d8f1f2395e3ce5e08be124f119 | 原生逐请求 details token 字段；mock-chat/fixed-prompt 仅为结果分组标签 |
| 2 | perf-benchmark | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/per-request.json>) | c49e38e6ad8481f4fcc686ff4a4f1c1b0494f624edb058ce05ff9e4fe2405e63 | 正式 SQLite/ResultReader 逐 Turn 服务 usage，另做独立事实复算 |
| 4 | EvalScope | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c4/native_request_facts.json>) | 642a8421e77ff7385c55d634fe753bcf8520f479ba325ecf396be695c0d93444 | 原生 SQLite 逐请求 usage 导出；未保存原始 SSE |
| 4 | vLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c4/request_outputs.json>) | 76b682f0ddec0c794255b4aa35c9775e785332ea5c7d2faca0b01ae13755aa6a | 原生 RequestFuncOutput；Chat transport 收到 usage 时覆盖 prompt_len/output_tokens，readiness 单独排除；未保存原始 SSE |
| 4 | GuideLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4-attempt2/benchmarks.json>) | 613b63f76fb9ac79e5f2ced73078e9dca364b592d4c36ee18aa1d70e3b6f1d29 | 原生请求对象 input/output_metrics，formatter 优先解析 server usage；未保存原始 SSE |
| 4 | AIPerf | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c4/artifacts/profile_export_raw.jsonl>) | 8739728d7176c8066770e69143b16ee16a173f8d8ccb2e7fc1b66186b22683d6 | 保存的原始 SSE 最终 usage；没有以本地 tokenizer 或上限替代 |
| 4 | AISBench | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c4/native/20261013_194249/performances/mock-chat/fixed-prompt_details.jsonl>) | 7c605fb74528034cc951481419bddfcec5fe26c9adfc600d19b375d82e821b02 | 原生逐请求 details token 字段；mock-chat/fixed-prompt 仅为结果分组标签 |
| 4 | perf-benchmark | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/per-request.json>) | bf29251bb2bebd273be1f632a8eb83fbf8c4a57761e3c4c383167813e0449f78 | 正式 SQLite/ResultReader 逐 Turn 服务 usage，另做独立事实复算 |
| 8 | EvalScope | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c8/native_request_facts.json>) | e794c56f59f2db5212d7e1ae6acb1a16c8287a48a46999a39275e13fd7db8b72 | 原生 SQLite 逐请求 usage 导出；未保存原始 SSE |
| 8 | vLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c8/request_outputs.json>) | 138f85262bbc1863937788081f7fc53fe09b958c293fe6f12faefd0cc5d5ece2 | 原生 RequestFuncOutput；Chat transport 收到 usage 时覆盖 prompt_len/output_tokens，readiness 单独排除；未保存原始 SSE |
| 8 | GuideLLM | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c8/benchmarks.json>) | 1a1d149471841de9b01f6dcaa4680ab4a4fb5f33fd990f3590d11c1a563eec82 | 原生请求对象 input/output_metrics，formatter 优先解析 server usage；未保存原始 SSE |
| 8 | AIPerf | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c8/artifacts/profile_export_raw.jsonl>) | bc54ca1a8c0f8a8fdea7d8f50f7503080ddefaa5f94c887c13aa0c8ec7f71bc1 | 保存的原始 SSE 最终 usage；没有以本地 tokenizer 或上限替代 |
| 8 | AISBench | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c8/native/20261013_195520/performances/mock-chat/fixed-prompt_details.jsonl>) | fe000f5ff64392469256508a1314e9eb5d61858ebb125efa72f54d8ab829a058 | 原生逐请求 details token 字段；mock-chat/fixed-prompt 仅为结果分组标签 |
| 8 | perf-benchmark | 8 | 1024 / 1024 | 256 / 256 | 0 | [逐请求原始来源](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/per-request.json>) | 1c5b5adfe11ae4158cbdd09c3be1fd318df5767135527e0038d04a40f885d3dc | 正式 SQLite/ResultReader 逐 Turn 服务 usage，另做独立事实复算 |

AISBench 的原生目录名 mock-chat/fixed-prompt 是适配脚本保留的性能分组标签；本实验的实际 endpoint/model 始终以 manifest/config 为准，是11434的 qwen3.5:0.8b真实服务。

对我们的正式 SQLite 结果，另外从原始整数纳秒事实独立复算请求身份、usage、TTFT、TPOT、E2E、各原生统计、窗口和吞吐，而不是调用生产指标公式验证自身。

| 并发 | 请求事实行数 | 独立复算 | 检查数 | 失败数 | 证据 |
| --- | --- | --- | --- | --- | --- |
| 1 | 8 | 通过 | 81 | 0 | [逐项证据](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/fact-validation.json>) |
| 2 | 8 | 通过 | 81 | 0 | [逐项证据](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/fact-validation.json>) |
| 4 | 8 | 通过 | 81 | 0 | [逐项证据](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/fact-validation.json>) |
| 8 | 8 | 通过 | 81 | 0 | [逐项证据](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/fact-validation.json>) |

ITL 的原始逐间隔样本已按运行时契约释放，独立核验只覆盖 telescoping mean/count；ITL 标准差与分位数保留正式聚合值，本次未独立复算。

我们的实际请求并发由整数纳秒请求区间独立叠加验证，采用半开区间并在相同时间先处理结束。时间加权平均并发为请求区间总时长除以最早开始至最晚结束的跨度；这些是客户端在途请求，不能据此证明服务端同时执行的请求数。

| 配置并发 | 实际峰值 | 时间加权平均 | 请求跨度秒 | 请求超时秒 | 证据 |
| --- | --- | --- | --- | --- | --- |
| 1 | 1 | 0.999349 | 106.000 | 60 | [区间及来源哈希](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/request-overlap.json>) |
| 2 | 2 | 1.905428 | 95.739 | 60 | [区间及来源哈希](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/request-overlap.json>) |
| 4 | 4 | 3.256341 | 93.054 | 300 | [区间及来源哈希](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/request-overlap.json>) |
| 8 | 8 | 4.862674 | 94.582 | 300 | [区间及来源哈希](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/request-overlap.json>) |

C1/C2 的请求超时为60秒且均未超时；C4/C8 提升至300秒以容纳CPU服务排队。只调整实验启动设置，未修改生产默认值或测量公式。

AIPerf 原始发包与响应额外审计：

| 并发 | 原始请求 | max_tokens/temperature/reasoning 参数一致 | 同一 prompt 集 | 非空 reasoning 帧 | 证据 |
| --- | --- | --- | --- | --- | --- |
| 1 | 8 | 8 | True | 0 | [原始 payload/响应](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/artifacts/profile_export_raw.jsonl>) |
| 2 | 8 | 8 | True | 0 | [原始 payload/响应](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c2/artifacts/profile_export_raw.jsonl>) |
| 4 | 8 | 8 | True | 0 | [原始 payload/响应](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c4/artifacts/profile_export_raw.jsonl>) |
| 8 | 8 | 8 | True | 0 | [原始 payload/响应](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c8/artifacts/profile_export_raw.jsonl>) |

## 每个工具的启动命令

下面保存已实际执行的 C1 命令。配置及实际 argv 保留绝对路径；临时环境和 tokenizer 目录需仍存在。其他并发命令在每组的执行 argv 链接中逐一保存。统一复现可使用文末四并发入口。

### EvalScope

调用原生 evalscope.perf.main.run_perf_benchmark(config)。只加载官方 serving/OpenAI/line_by_line 注册，跳过不相关准确性和数据集插件；使用原始 HTTP 与指标代码。

实际启动/生成配置命令：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
/tmp/perf-benchmark-cross-tools-2026-10-13/evalscope-env/bin/python '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/evalscope_aisbench.py' --tool evalscope --root /Users/zcw/Desktop/workspace/evalscope --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1' --count 8 --stream --timeout 3600
```

启动命令及该工具保存的运行元数据：[command.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/command.json>)。

原生函数入口、加载范围及产物清单：[adapter_result.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/adapter_result.json>)。

各并发的实际命令： [C1](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c1/harness-command.json>)、[C2](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2-attempt2/harness-command.json>)、[C4](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c4/harness-command.json>)、[C8](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c8/harness-command.json>)。

### vLLM

调用原生 vllm.benchmarks.serve.benchmark。macOS 不安装推理 engine，scoped loader 排除五项 CLI/engine 导入，原有 22 个函数/class 节点保持不变；原始 transport/计时/指标均保留。每组额外 1 次原生 readiness 请求不计入 8 个测量请求。

实际启动/生成配置命令：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
/tmp/perf-benchmark-cross-tools-2026-10-13/guidellm-env/bin/python '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/vllm.py' --source-root /Users/zcw/Desktop/workspace/vllm-main --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1' --requests 8
```

工具原生入口保存的 argv（补齐对应 adapter 的启动环境）：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
env PYTHONDONTWRITEBYTECODE=1 /tmp/perf-benchmark-cross-tools-2026-10-13/guidellm-env/bin/python '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/vllm.py' --source-root /Users/zcw/Desktop/workspace/vllm-main --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1' --requests 8
```

启动命令及该工具保存的运行元数据：[command.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1/command.json>)。

各并发的实际命令： [C1](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c1/harness-command.json>)、[C2](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c2/harness-command.json>)、[C4](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c4/harness-command.json>)、[C8](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/vllm-c8/harness-command.json>)。

### GuideLLM

使用安装自本地源码的原生 guidellm run CLI，生成场景 JSON、JSONL 数据和官方 reports。Chat formatter 的 extras.body 明确追加 Ollama 接受的 max_tokens；原生 max_completion_tokens/ignore_eos/stop 字段仍由工具生成。C2 原始尝试在原生进程收尾只交接7/8结果；后续通过官方 GUIDELLM__MAX_WORKER_PROCESSES=1、GUIDELLM__MP_POLL_INTERVAL=1 设置收尾，单 worker 的异步请求上限仍取实际并发数，原始计时和公式未修改。每轮实际环境以 command.json 为准，保留原7/8证据。

实际启动/生成配置命令：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
/tmp/perf-benchmark-cross-tools-2026-10-13/guidellm-env/bin/python '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/guidellm_aiperf.py' --tool guidellm --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1' --requests 8 --stream --use-legacy-max-tokens --timeout 3600
```

工具原生入口保存的 argv（补齐对应 adapter 的启动环境）：

```bash
cd /Users/zcw/Desktop/workspace/guidellm-main
env HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 TOKENIZERS_PARALLELISM=false NO_COLOR=1 /tmp/perf-benchmark-cross-tools-2026-10-13/guidellm-env/bin/guidellm run --config '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/scenario.json' --disable-console
```

启动命令及该工具保存的运行元数据：[command.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/command.json>)。

GuideLLM 官方进程设置与原生 request_start/request_end 区间叠加得到的实际在途峰值：

| 请求并发设置 | MAX_WORKER_PROCESSES | MP_POLL_INTERVAL 秒 | 请求区间峰值 |
| --- | --- | --- | --- |
| 1 | 未显式覆盖 | 未显式覆盖 | 1 |
| 2 | 1 | 1 | 2 |
| 4 | 1 | 1 | 4 |
| 8 | 1 | 1 | 8 |

进程数与异步请求并发独立；单 worker 不表示只能发送一个并发请求。

各并发的实际命令： [C1](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c1/harness-command.json>)、[C2](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2-attempt2/harness-command.json>)、[C4](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4-attempt2/harness-command.json>)、[C8](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c8/harness-command.json>)。

### AIPerf

使用安装自本地源码的原生 aiperf profile CLI。single_turn.extra 注入 reasoning_effort 字符串 none 与 temperature0，原生 --use-legacy-max-tokens 选择 max_tokens；避免 CLI extra_inputs 重复类型转换把字符串 none 变成 null。

实际启动/生成配置命令：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
/tmp/perf-benchmark-cross-tools-2026-10-13/aiperf-env/bin/python '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/guidellm_aiperf.py' --tool aiperf --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2' --requests 8 --stream --use-legacy-max-tokens --timeout 3600
```

工具原生入口保存的 argv（补齐对应 adapter 的启动环境）：

```bash
cd /Users/zcw/Desktop/workspace/aiperf-main
env HF_DATASETS_OFFLINE=1 TOKENIZERS_PARALLELISM=false NO_COLOR=1 /tmp/perf-benchmark-cross-tools-2026-10-13/aiperf-env/bin/aiperf profile --model qwen3.5:0.8b --endpoint-type chat --url http://127.0.0.1:11434 --endpoint /v1/chat/completions --tokenizer /private/tmp/perf-benchmark-ollama-2026-10-13/tokenizer --input-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/fixture.jsonl' --custom-dataset-type single_turn --dataset-sampling-strategy sequential --random-seed 42 --concurrency 1 --request-count 8 --use-server-token-count --ui none --no-server-metrics --no-gpu-telemetry --export-level raw --output-artifact-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/artifacts' --streaming --use-legacy-max-tokens
```

启动命令及该工具保存的运行元数据：[command.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/command.json>)。

各并发的实际命令： [C1](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1-attempt2/harness-command.json>)、[C2](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c2/harness-command.json>)、[C4](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c4/harness-command.json>)、[C8](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c8/harness-command.json>)。

### AISBench

调用原生 ais_bench.benchmark.cli.main。macOS 启动前选择 fork；24-byte 进度 IPC 初始化只写逻辑长度，避免页大小 SharedMemory 全缓冲赋值失败。请求收发、响应解析、计时、指标计算及 IPC 消费代码保持原实现；平台适配源代码和哈希单独保留。

实际启动/生成配置命令：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
/tmp/perf-benchmark-cross-tools-2026-10-13/aisbench-env/bin/python '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/evalscope_aisbench.py' --tool aisbench --root /Users/zcw/Desktop/workspace/benchmark --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2' --count 8 --stream --timeout 3600
```

工具原生入口保存的 argv（补齐对应 adapter 的启动环境）：

```bash
cd /Users/zcw/Desktop/workspace/benchmark
env 'PYTHONPATH=/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/aisbench_platform:/Users/zcw/Desktop/workspace/benchmark:/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners' TOKENIZERS_PARALLELISM=false PERF_BENCHMARK_AIS_PLATFORM=1 'PERF_BENCHMARK_PLATFORM_PROVENANCE=/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/platform-provenance.json' /tmp/perf-benchmark-cross-tools-2026-10-13/aisbench-env/bin/python -c 'from evalscope_aisbench import aisbench_main; aisbench_main()' '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/config.py' -m perf --work-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/native' --num-prompts 8 --num-warmups 0 --max-num-workers 1 --debug
```

启动命令及该工具保存的运行元数据：[command.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/command.json>)。

原生函数入口、加载范围及产物清单：[adapter_result.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/adapter_result.json>)。

macOS 平台适配的完整源代码及 SHA-256：[platform-provenance.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/platform-provenance.json>)。

各并发的实际命令： [C1](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1-attempt2/harness-command.json>)、[C2](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c2/harness-command.json>)、[C4](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c4/harness-command.json>)、[C8](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c8/harness-command.json>)。

### perf-benchmark

调用正式生产入口 uv run perf-benchmark run Run.yaml，观察/Trace 关闭、warmup0、retry0，结果通过 Metrics→Saver→SQLite→ResultReader。commit 标识只表示底层 HEAD，包含本工作区未提交的 accuracy 修复。

实际启动/生成配置命令：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
'/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.venv/bin/python' '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/cross_tool_runners/ours.py' --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --completion-tokens 256 --reasoning-effort none --concurrency 1 --output-dir '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2' --requests 8 --stream --timeout 3600
```

工具原生入口保存的 argv（补齐对应 adapter 的启动环境）：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
env HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 TOKENIZERS_PARALLELISM=false NO_COLOR=1 uv run perf-benchmark run '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/Run.yaml'
```

启动命令及该工具保存的运行元数据：[command.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/command.json>)。

各并发的实际命令： [C1](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1-attempt2/harness-command.json>)、[C2](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c2/harness-command.json>)、[C4](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c4/harness-command.json>)、[C8](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c8/harness-command.json>)。

四个并发按序执行的复现入口（写入新的 replay 目录）：

```bash
cd '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored'
'/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.venv/bin/python' '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/ollama_compare.py' --base-url http://127.0.0.1:11434/v1 --model qwen3.5:0.8b --tokenizer /private/tmp/perf-benchmark-ollama-2026-10-13/tokenizer --prompts-file '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/workload/prompts.json' --requests 8 --concurrencies 1 2 4 8 --output '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/replay' --timeout 3600
```

报告重建：

```bash
'/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/.venv/bin/python' '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/ollama_report.py' --evidence-root '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13' --output '/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/docs/research/ollama-six-tool-1k-256-2026-10-13.md'
```

## 失败尝试与保留证据

正式对照按 experiment-results.json 中选中的最终尝试显示。启动环境失败或请求参数不一致的早期尝试单独保留，不能计入服务失败率或拿来替代当前有效结果。

| 尝试 | 状态 | 退出码 | 原因 | 事实 | 日志 |
| --- | --- | --- | --- | --- | --- |
| aiperf-c1 | failed | 0 | invalid workload: native CLI converted reasoning_effort string none to null; actual output includes reasoning and prompt usage is 1022 rather than 1024 | [manifest](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1/run-manifest.json>) | [日志](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aiperf-c1/harness.log>) |
| aisbench-c1 | failed | 1 | initial launcher inherited USE_TORCH=0; the native CLI failed importing LRScheduler before measured requests; rerun with normal Torch environment | [manifest](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1/run-manifest.json>) | [日志](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/aisbench-c1/harness.log>) |
| evalscope-c2 | cancelled | None | owned harness process group was interrupted to restart with a durable TMPDIR and normal Torch environment; this partial attempt is excluded, native artifacts retained | [manifest](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2/run-manifest.json>) | [日志](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/evalscope-c2/harness.log>) |
| guidellm-c2 | failed | 0 | native terminal request counts do not cover the full corpus successfully | [manifest](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2/run-manifest.json>) | [日志](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c2/harness.log>) |
| guidellm-c4 | failed | 0 | native terminal request counts do not cover the full corpus successfully | [manifest](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4/run-manifest.json>) | [日志](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/guidellm-c4/harness.log>) |
| ours-c1 | failed | 1 | initial launcher inherited a deleted context-mode TMPDIR; uv failed before production CLI execution; rerun with a durable experiment TMPDIR | [manifest](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1/run-manifest.json>) | [日志](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/ours-c1/harness.log>) |

最终实验索引：[experiment-results.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/runs/experiment-results.json>)。本报告生成器仅读取本地结果，不发送 HTTP 请求、不修改原生 report，也不按服务耗时反推不存在的 GPU 或模型内部计时。

## 仓库最终验证

| 命令 | 退出码 | 运行秒 |
| --- | --- | --- |
| `uv lock --check` | 0 | 0.102 |
| `uv run pytest` | 0 | 345.833 |

1412 passed, 47 skipped in 344.99s (0:05:44)

验证记录：[verification.json](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/verification.json>)；日志：[verification.log](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/benchmarks/reports/ollama-cross-tool-2026-10-13/verification.log>)。
