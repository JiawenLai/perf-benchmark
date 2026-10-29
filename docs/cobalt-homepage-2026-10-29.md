# Cobalt 首页交付记录 · 2026-10-29

后续按用户修正：只保留 Cobalt，移除分类标签与分组知识区，全部名词混合流动，内容集中到单个 JSON。当前使用方式见 [首页内容配置](homepage-content.md)。下方保留初版的来源与验证记录。

体验入口：[模拟环境首页](http://127.0.0.1:8097/#/dashboard)，正式本地服务为 [8088 首页](http://127.0.0.1:8088/#/dashboard)。已有页面需要刷新以加载新资源。

## 本轮变化

将真实平台概览首页改成适合 LLM inference 工具的 Cobalt 方向：浅色底、钴蓝按钮、ASCII 流动背景、四组可读名称及石墨色图表。文案直接说明功能，保留启动、测试中心、结果对比和原有路由。本轮未改测试执行、测量公式、结果事实或工作台页面布局。

背景支持暂停、继续、页面隐藏和离开视口自动停止；减少动态效果下保持静态。知识区使用普通链接，无额外服务调用。图表继续使用项目已有 Plotly，单图切换三个指标，支持三种负载和采样表；补充容器缩放监听，修复父容器变窄后曲线仍保留旧宽度的问题。

## 名称与来源

以下名称是知识示例，不构成平台支持、部署或测试验收声明。每个名称都链接到对应官方资料。

| 类别 | 示例与官方资料 |
| --- | --- |
| 模型 | [Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B)、[DeepSeek-R1](https://github.com/deepseek-ai/DeepSeek-R1)、[Llama-3.3-70B-Instruct](https://huggingface.co/meta-llama/Llama-3.3-70B-Instruct) |
| 硬件 | [NVIDIA H100](https://www.nvidia.com/en-us/data-center/h100/)、[H200](https://www.nvidia.com/en-us/data-center/h200/)、[B200](https://docs.nvidia.com/enterprise-reference-architectures/hgx-ai-factory-h100-h200-b200/latest/components.html) |
| 推理引擎 | [vLLM](https://github.com/vllm-project/vllm)、[SGLang](https://github.com/sgl-project/sglang)、[TensorRT-LLM](https://github.com/NVIDIA/TensorRT-LLM) |
| 数据集 | [LongBench](https://github.com/THUDM/LongBench)、[UltraChat](https://huggingface.co/datasets/HuggingFaceH4/ultrachat_200k)、[BFCL](https://gorilla.cs.berkeley.edu/leaderboard.html) |

另外展示 prefill、decode、KV cache、TTFT、TPOT、ITL、E2E、streaming、continuous batching 等术语；不附加未经验证的性能数值。

## 验证

最终构建、310 项前端单元测试、46 项工作台浏览器回归、9 项模拟环境交互回归、格式检查、`git diff --check` 与 `uv lock --check` 已通过。图表缩放修复后，预先固定的五次专项检查全部通过；完整回归另行覆盖缩小、切换指标及恢复宽度。

首次完整回归为 45 通过、1 失败：图表容器变窄后保留旧宽度。单纯触发自动缩放仍存在初始化竞态，固定五次检查中有两次失败。最终改为在容器变化、图表初始化及图表更新完成时核对实际 SVG 尺寸，必要时调用 Plotly 的显式布局更新；相同尺寸不重复更新。上述最终结果来自该修复后的版本。

首页检查覆盖 1440、768、390 像素布局、十二个官方链接、背景暂停与继续、离屏停止、减少动态效果、键盘跳转与焦点、演示采样稳定性、移动导航和真实启动入口；确认首页不调用 `/api`。

Hallmark 独立复核发现并修复：背景重复名称叠字、桌面章节标题偏弱、说明区标题垂直错位。修正后复核结论为 `ship`，不代表完整无障碍认证或模型性能验收。

界面证据：[桌面全页](../.hallmark/cobalt-home-2026-10-29/desktop-full.png)、[手机全页](../.hallmark/cobalt-home-2026-10-29/mobile-full.png)。

本轮无后端执行路径改动，未重跑 Python/Rust 全量测试或真实模型性能验收；不把合成演示作为实测结论。未提交或推送代码。
