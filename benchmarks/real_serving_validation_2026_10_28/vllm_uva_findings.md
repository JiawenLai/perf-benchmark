# vLLM 0.29.0 / WSL UVA 启动失败：只读核查

2026-10-28。没有修改本工具或外部库，没有发送推理。原部署失败不属于 benchmark 执行失败。

## 采用方案：WSL pinned memory 官方 opt-in，保留 V2

后续实际 GPU 探针已于 `2026-10-27T18:57:25Z` 成功：相同镜像只增加
`VLLM_WSL2_ENABLE_PIN_MEMORY=1`，kernel 为 `5.15.146.1-microsoft-standard-WSL2`，
`pin_memory_available=true`、`uva_available=true`、`cpu_pinned=true`；UvaBuffer 映射后的真实
GPU 读回求和为 28，等于预期 28。原始命令和完整输出保存在
`.scratch/real-serving-2026-10-28/remote/20261027T185725293603.json`。

据此主代理选择仅添加 `VLLM_WSL2_ENABLE_PIN_MEMORY=1`，保留默认 V2、原镜像和其余部署参数。
这是官方配置加真实能力探针支持的单变量方案。GPU 小探针通过不等于模型服务已健康或基准验证已完成；
后续服务启动和推理结果分别留档。最初的失败部署及以下源码分析全部保留。

## 原候选方案：显式选择 V1

在 GPU 探针结果获得前，原候选为保留其他部署参数，仅在 Docker 容器环境增加：

```text
VLLM_USE_V2_MODEL_RUNNER=0
```

这是 vLLM 0.29.0 自身提供的模型执行器选择，不需要修改 UVA 判断、替换库或在本工具加兼容层。明确假设是：当前失败来自默认 V2 执行器初始化时硬性要求 UVA；选择原有 V1 执行器可避开该初始化路径。该候选没有执行；当前已采用上面的 WSL opt-in 方案，不能把候选源码可行当作已启动。

## 实际失败链

本地保存的原始远端日志：`.scratch/real-serving-2026-10-28/remote/20261027T185326362619.json`。

日志显示 vLLM `0.29.0`，先打印 `gpu_worker.py:429 Using V2 Model Runner`，随后 `RequestState → StagedWriteTensor → UvaBuffer`，在 `gpu/buffer_utils.py:47` 抛出 `RuntimeError("UVA is not available")`。服务在 EngineCore 初始化阶段失败，没有进入基准测试。

## 官方 0.29.0 owning source

官方 tag `v0.29.0` 查询到 commit `98dff2a81d747d1dba01a47f939f48c3526d4206`。下面行号来自下载保存的原始文件；网页工具渲染会压缩空行，不能用渲染行号判断镜像版本差异。

| 文件 | 原始行 | 实际作用 |
| --- | ---: | --- |
| `vllm/envs.py` | 348–351、2035–2037 | `maybe_convert_bool` 通过整数转换解析环境变量；`0` 是 False；未设为 None。 |
| `vllm/config/vllm.py` | 645–677 | `use_v2_model_runner` 优先返回显式环境值；没有禁用条件时默认 True。 |
| `vllm/v1/worker/gpu_worker.py` | 457–476 | True 导入 `v1/worker/gpu/model_runner`；False 导入 `v1/worker/gpu_model_runner`，实例化正式 V1 执行器。 |
| `vllm/v1/worker/gpu/buffer_utils.py` | 44–50 | `UvaBuffer` 首先检查 UVA，再分配 pinned CPU tensor 和 accelerator view。 |
| `vllm/utils/platform_utils.py` | 51–58 | UVA 可用性依赖 pin-memory 可用性或 CPU 平台，不是单纯 `torch.cuda.is_available()`。 |
| `vllm/platforms/cuda.py` | 289–309 | WSL kernel 版本检查后，pin memory 由官方 `VLLM_WSL2_ENABLE_PIN_MEMORY` 决定。 |

固定源码：[环境变量](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/envs.py#L2035)、[选择逻辑](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/config/vllm.py#L645)、[worker 路径](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/v1/worker/gpu_worker.py#L457)、[UVA 初始化](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/v1/worker/gpu/buffer_utils.py#L44)。

V1 的功能限制由 `_get_v1_model_runner_unsupported_features` / `_validate_v1_model_runner` 明确拒绝，包括 PCP、多种特定推测解码、diffusion 和 batch-sharded sampling。此次普通单 GPU Qwen3.5 服务没有请求这些能力；仍以真实启动配置检查为准，不承诺所有模型/高级功能通用等价。

## WSL 专用的另一官方配置

0.29.0 源码和版本化文档已包含 `VLLM_WSL2_ENABLE_PIN_MEMORY=1`。CUDA 平台先检查 WSL2 kernel 至少 `4.19.121`；满足后该变量可启用默认关闭的 pinned memory，供需要 UVA 的 V2/offloading 使用。见[版本化环境变量文档](https://docs.vllm.ai/en/v0.29.0/configuration/env_vars/)与[平台判断](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/platforms/cuda.py#L289)。

该方案保留 V2；上面的实际镜像探针已确认开关、兼容 kernel 和 pinned-memory/UVA GPU 读回。不要与 `VLLM_USE_V2_MODEL_RUNNER=0` 同时改变，否则无法归因。不把 CPU offload 专用 `VLLM_WEIGHT_OFFLOADING_DISABLE_UVA` 当作通用 V2 缓冲开关。

## 版本与证据保留

- 官方原始六文件和 SHA：`.scratch/real-serving-2026-10-28/vllm-uva-source-research/official-v0.29.0/`、`provenance.json`；tag 身份在 `tag-reference.json`。主代理取得的真实镜像原文应与这些 SHA 比较，实际镜像优先。
- 工作区旁的本地源码实际为 `/Users/zcw/Desktop/workspace/vllm-main/`，不是 `vllm/`。它没有 `.git`，六个相关文件仅两个与官方 tag 相同，因此只作旁证，不声称它就是镜像 0.29.0。
- 本地 archive 也有两个官方环境变量，但默认选择规则与 tag 不完全相同；不能混用其默认值解释当前镜像。
- 本次子代理只读核查，没有自行部署或发送 HTTP 推理。主代理后来执行并提供了上述一次真实 GPU 探针证据。后续一次启动失败应保留全日志，不重跑至通过；新的失败需重新提出明确假设。
