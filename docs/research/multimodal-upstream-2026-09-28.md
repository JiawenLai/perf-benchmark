# 多模态 Serving 压测：数据集接入与工具对标报告（2026-09-28）

本报告以当前工作区源码、现有测试和官方数据集页面、维护者仓库及工具文档为证据；没有下载受限数据集，也没有运行外部工具或真实 vLLM/SGLang 服务。工作区当时已有其他未提交改动，因此“当前能力”指本次读取到的工作区，不代表已经在正式环境验收。数据集的原始任务通常是**能力评价**；将其作为吞吐、时延压测输入是另一个用途，不能把正确率、视觉 token 数或服务内部耗时从请求形状直接推断出来。

## 结论先行

项目已有**已转换 JSON 多模态请求的发送通路**和 **ServeGen `mm-image` 合成负载**，但尚无粘贴材料中七组真实数据集的专属 Normalization，也没有可靠的图像/视频负载画像与按模态分组分析。建议先完成 **WildVision-Bench 500 条固定图文集**的最小端到端接入，随后再做 VisionArena-Chat 的多轮会话。视频先研究目标服务接口与 Video-MME 的帧抽样语义，再独立立项；它并不是“再加一个 Normalization”即可完成。

现有能力和差距必须分开表述：能把预先写好的 `image_url`/`input_audio` JSON 原样送到服务，**不等于**能直接读取 HF Image/Video 字段、复现官方题目、按原始会话时序发压或得到准确的视觉 token 及 encoder 耗时。

## 粘贴材料中的数据集

| 数据集 | 官方事实 | 用于性能测试时要保留的边界 |
| --- | --- | --- |
| VisionArena-Chat | LMArena 数据卡列出约 20 万段真实用户与 VLM 会话，`conversation`、`num_turns`、`tstamp` 和图像字节等字段；**每段会话只有一张图像**。数据集需要接受专用协议，且有不得向第三方转移数据等条款。[数据卡](https://huggingface.co/datasets/lmarena-ai/VisionArena-Chat) | 多轮会话不等于多图请求；`tstamp` 是会话时间戳字段，数据卡没有逐请求/逐轮到达时间序列，不能直接称为生产 trace replay。许可、访问与本地保存方式须先确认。vLLM 的内置 VisionArena 采样器只取首轮内容与 `images[0]`，并指定默认期望输出 128 tokens；不能用它证明完整多轮 replay。[vLLM 数据集实现](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/datasets/datasets.py) |
| VisionArena-Battle / Bench | Battle 是另一个受访问条件约束的数据集，约 30K 段用户与两模型的对战会话和偏好投票；Bench v0.1 是另外精选的 500 个单图问题，用 VLM judge 近似偏好排名。[Battle 数据卡](https://huggingface.co/datasets/lmarena-ai/VisionArena-Battle) · [Bench 数据卡](https://huggingface.co/datasets/lmarena-ai/vision-arena-bench-v0.1) | 不能把 Chat、Battle、Bench 相加后称为一个可直接下载的 230K 流量 trace；三者字段、访问条件和评价目标不同。 |
| WildVision-Bench | 官方仓库的 `vision_bench_0617` 和 `vision_bench_0701` 均为精选 500 个 image-instruction pairs；原评价流程将模型回答同参考模型回答交给 judge 比较。[WildVision-Bench](https://github.com/WildVision-AI/WildVision-Bench) | 可作固定小样本回归；500 个精选问答并非生产到达率或输出长度分布。 |
| MMMU / MMMU-Pro | MMMU 官方仓库称原版 11.5K 问题、30 学科、183 子领域、32 种图像类型；MMMU-Pro 增加筛掉纯文本可答问题、更多干扰选项和 vision-only 设置。[MMMU](https://github.com/MMMU-Benchmark/MMMU) | 题目适合做图文理解场景，不能据学科标签保证长 decode；输出上限和采样参数应单独固定。 |
| MMBench | 官方仓库给出英语/中文 Dev、Test split，题目为多项选择，正式评估采用 CircularEval 与回答选项提取。[MMBench](https://github.com/open-compass/MMBench) | 重复旋转题目可能放大同图/同 prompt 缓存命中；性能负载须保留是否展开 CircularEval 的标记。 |
| OCRBench v2 | 作者仓库称 v2 为双语、31 场景、10,000 个经人工核验的问答；原版 OCRBench 为 1,000 个问答。仓库还声明 v2 的 private dataset 已发布。[OCRBench](https://github.com/qywh2023/OCRbench) | “OCR 场景”本身不保证高分辨率或特定视觉 token 数；要从实际图像字节测宽高、格式与大小，并按模型处理器核实视觉 token。 |
| MathVista | 官方仓库称 6,141 个样本，来自 28 个已有数据集和 3 个新数据集；`testmini` 1,000，`test` 5,141，包含 `question`、`query`、`image` 等字段。[MathVista](https://github.com/lupantech/MathVista) | 适合固定视觉数学题集；“推理题”不必然生成长输出。官方仓库也说明其 EvalScope 集成与官方评分可能在提示词、答案提取、归一化上不同。 |
| Video-MME | 官方仓库称 900 个视频、合计 254 小时、2,700 个问答，包含不同时长及字幕/音频场景。[Video-MME](https://github.com/MME-Benchmarks/Video-MME) | 视频压测需显式固定视频字节、帧抽样/fps、分辨率、字幕与音频；按帧作为多图发送与上传原视频不应混成同一条件。 |

粘贴材料所建议的 VisionArena/OCRBench/MMMU 百分比分层是可讨论的**人工负载配比**，并非这些数据集或压测工具发布的线上流量事实。VisionArena-Chat 数据卡虽含会话 `tstamp`，并未给出每个 Turn 的服务端请求到达时间；AIPerf 的 VisionArena 教程用 `--request-count 10 --concurrency 4` 生成压测负载，而不是按原始请求时间 replay。[VisionArena 数据卡](https://huggingface.co/datasets/lmarena-ai/VisionArena-Chat) · [AIPerf 教程](https://docs.nvidia.com/aiperf/tutorials/datasets-inputs/profile-with-vision-arena-dataset)

## GitHub 工具对照

| 工具 | 已核实的多模态能力 | 可借鉴点及限制 |
| --- | --- | --- |
| NVIDIA AIPerf | 官方 VisionArena 教程以 `--public-dataset vision_arena` 对 OpenAI-compatible chat endpoint 压测，需 HF 鉴权；公共数据集列表还含 `mmstar`、`mmvu`、`llava_onevision`。自定义 `single_turn`/`multi_turn` 可带图像/音视频，媒体本地文件可转 base64；官方说明现有 trace replay 数据是 text-only。[VisionArena 教程](https://docs.nvidia.com/aiperf/tutorials/datasets-inputs/profile-with-vision-arena-dataset) · [自定义数据集](https://docs.nvidia.com/aiperf/tutorials/datasets-inputs/custom-dataset-guide) · [CLI 选项](https://docs.nvidia.com/aiperf/dev/reference/command-line-options) | 借鉴“预置数据集转换器 + 通用多轮输入 + 合成媒体”分层，以及请求形状控制。它的 VisionArena 教程只说明图文请求可成功压测，并未证明原始多轮时序重放。 |
| vLLM `bench serve` | 官方 CLI 提供 VisionArena-Chat 的 HF 入口、`custom_image` JSONL（有序多图及交错 text/image content）、`custom_audio`，并给出 ShareGPT4V/ShareGPT4Video、随机图像/视频示例；多模态在线请求走 `openai-chat`。[CLI 指南](https://github.com/vllm-project/vllm/blob/main/docs/benchmarking/cli.md) | 借鉴内容部件顺序、媒体本地路径与 data URL 的显式处理、数据集采样与 endpoint 的兼容校验。内置 VisionArena 采样器当前只取首轮/首图。[实现](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/datasets/datasets.py) |
| SGLang `bench_serving` | 官方指南列 `image` 合成图像（数量、分辨率、格式、random/blank）、MMMU Math split，支持 OpenAI-compatible chat 和原生 endpoint，报告 TTFT/ITL/E2E 等。[指南](https://github.com/sgl-project/sglang/blob/main/docs/docs/developer_guide/bench_serving.mdx) | 借鉴可控图像数量/分辨率与缓存状态实验。该指南列出的现成数据集没有 VisionArena、WildVision、OCRBench v2、MathVista、Video-MME 适配。 |
| GuideLLM | 官方仓库声明文本、图像、音频、视频及 HF/File/Synthetic/Custom 数据源；`synthetic_image`、`synthetic_video` 可与文本组合，显式控制宽高、图片数、帧数、fps、编码内容；音频指南提供音频时长/样本/字节等度量。[README](https://github.com/vllm-project/guidellm) · [合成视觉](https://github.com/vllm-project/guidellm/blob/main/docs/guides/multimodal/synthetic_vision.md) · [音频](https://github.com/vllm-project/guidellm/blob/main/docs/guides/multimodal/audio.md) | 借鉴合成负载中“真实压缩大小 vs 随机噪声最坏线缆大小”及缓存重复条件的区分。现有材料没有证明上述七个具名数据集均有内置适配器。 |
| vLLM-Omni `bench serve --omni` | 官方指南列图像、视频、音频随机多模态输入；Video-MME 适配器可从 HF 或本地镜像读取，默认 MiniCPM 帧打包最多 96 帧，并报告 HTTP 失败是否计入准确率、跳过样本和重复题目等信息。[Omni 指南](https://github.com/vllm-project/vllm-omni/blob/main/docs/cli/bench/serve.md) | 借鉴视频打包策略作为显式实验条件、样本覆盖与跳过/失败分母。其内部 stage、音频 packet、视频生成耗时等值依赖服务端返回；纯客户端不能据 E2E 拆出视觉 encoder/prefill/decode。 |
| AISBench Benchmark / EvalScope | AISBench 官方数据集文档明确列出 OCRBench_v2 和 Video-MME 的多模态理解数据集；EvalScope 的 VLMEvalKit 后端列 MMBench、MathVista、Video-MME 等评价集。**EvalScope Perf 是另一路入口**，提供 `random_vl` 合成图文负载、`flickr8k`、图像宽高/数量及用于本地 token 估计的 patch size。[AISBench 数据集](https://github.com/AISBench/benchmark/blob/master/docs/source_zh_cn/get_started/datasets.md) · [EvalScope VLMEvalKit](https://github.com/modelscope/evalscope/blob/main/docs/en/user_guides/backend/vlmevalkit_backend.md) · [EvalScope Perf 参数](https://github.com/modelscope/evalscope/blob/main/skills/evalscope/perf-reference.md) | 借鉴能力评分与服务压测的分离；VLMEvalKit 支持某评价集不代表 Perf 可直接用它压测。`image_patch_size` 是本地估计参数，不能当成服务器的正式视觉 token usage。 |

## 对报告结论有约束的事实

1. **媒体形状与模型视觉 token 不相同。** 客户端可直接测图像宽高、编码、字节数、图片/帧数量；实际视觉 token 与裁剪/patch 策略依赖模型处理器或服务端 usage，不能由 `width × height` 通用换算。[vLLM 多模态输入](https://github.com/vllm-project/vllm/blob/main/docs/features/multimodal_inputs.md)
2. **压测输出长度不是数据集自然属性。** vLLM 的 VisionArena 适配器使用默认期望输出 128 tokens；它不是原始用户/模型回答长度的重放。[vLLM 数据集实现](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/datasets/datasets.py)
3. **内部耗时与资源指标须按来源标注。** vLLM-Omni 文档中的 stage timing、峰值显存依赖服务端字段；只用 OpenAI-compatible HTTP 返回不足以声称测到 vision encoder 或 GPU 内部阶段。[Omni 指南](https://github.com/vllm-project/vllm-omni/blob/main/docs/cli/bench/serve.md)
4. **Video-MME 的封装方式是测量条件。** 官方基准给视频问答；vLLM-Omni 默认打包为抽帧后的 `image_url`，96 帧与 64 帧方案不等价。[Video-MME](https://github.com/MME-Benchmarks/Video-MME) · [Omni 指南](https://github.com/vllm-project/vllm-omni/blob/main/docs/cli/bench/serve.md)
5. **官方工具也区分质量与速度。** vLLM-Omni 的 Video-MME 文档同时给答案准确率、HTTP 失败、跳过行、重复题目标识；这些分母须分别保存，才能让质量与性能关联有据可查。[Omni 指南](https://github.com/vllm-project/vllm-omni/blob/main/docs/cli/bench/serve.md)

## 本仓实际数据流与差距

当前主路径是 `hf-datasets Loader → Normalization → Selector → PreparedCorpus → Scheduler → Executor → Metrics → SQLite Saver → ResultReader/Exporter`。Loader 迭代 Arrow batch；`RecordNormalizationPlugin` 按行产生 `TurnDraft`；Host 把 `draft.request` 序列化为 **JSON bytes** 放入一次性 BlobStore，并在选中后用 `PayloadRef` 与 mmap view 组装请求。OpenAI Chat Executor 的 snapshot 模式把已归一化 JSON 拼上模型、输出上限等参数并交给 Rust HTTP 发送。参见 [Loader](../../perf_benchmark/plugins/loader/hf_datasets/__init__.py)、[Normalization 契约](../../perf_benchmark/pipeline/contracts/normalization.py)、[准备 Host](../../perf_benchmark/pipeline/preparation/streaming.py)、[Chat 请求构造](../../perf_benchmark/plugins/executor/openai_chat/request.py)。

| 边界 | 当前已实现 | 对真实多模态数据集的差距 |
| --- | --- | --- |
| 媒体请求发送 | OpenAI Chat snapshot 保留 JSON 内容部件并把 BlobStore 的只读 view 放进正文；已有[图像和音频 snapshot 单测](../../tests/executor/test_openai_chat.py)及[含 `image_url` 的端到端 mock 测试](../../tests/e2e/test_normalization_plugins.py)。`dataset prepare-trace` 的 ServeGen `mm-image` 可生成图文 data URL，保留目标图像 token 与本地 processor 估值，并明确拒绝其音频/视频分支。[实现](../../perf_benchmark/corpus/trace_servegen.py) | 这证明线缆构造与 mock 收发，不证明七个具名数据集可直接加载，也不证明目标 vLLM/SGLang 对同一请求形状兼容。ServeGen 是统计合成图像，不能充当真实图像数据集。 |
| 原始资产 → 请求 | HF Loader 能读取支持的本地/HF 数据集并给出 Arrow batch；`openai-messages` 接受已有 `messages` 列表。[Loader](../../perf_benchmark/plugins/loader/hf_datasets/__init__.py) · [Normalizer](../../perf_benchmark/plugins/normalization/openai_messages/__init__.py) | 没有上述数据集的字段、split、图片字节/路径、提示词、题目 ID 与多轮映射。`TurnDraft.request` 当前须可 JSON 序列化；原始 image bytes/PIL/HF Image 值不能直接传入。缺媒体格式、尺寸、数量、损坏/缺失资产的预检查与本地确定性编码。 |
| 多轮与到达 | `Run → Trial → Session → Turn`、recorded/live history 和 Scheduler 的现有负载模型可复用。[领域模型](../../perf_benchmark/core/models.py) · [Chat 内容拼接](../../perf_benchmark/plugins/executor/openai_chat/content.py) | VisionArena 会话需按原始轮次明确 user/assistant、记录回复与 live 回复取舍；会话时间戳不能冒充逐 Turn 到达时间。质量集通常没有到达时间，只能声明合成 arrival/concurrency。 |
| 画像与测量 | 请求画像有文本字符、token 估值、body bytes；正式输入/输出 token 以服务端 usage 为准，TTFT/E2E 在公共 Metrics 计算。[画像](../../perf_benchmark/core/profiles.py) · [公式](../../perf_benchmark/plugins/metrics/standard/formulas.py) | 尚无 image_count、宽高、编码字节、帧数/时长、媒体处理方式的类型化画像与分组。`openai-messages` 在缺声明 token count 时可能对整个 JSON 文本计数，把 data URL 的 base64 当文本 token；该估值不可当实际多模态输入 token。视觉 token、encoder/prefill 阶段耗时与 GPU 指标目前只能依赖服务端 usage/诊断来源，缺失时应标 unavailable。 |
| 结果与可比性 | SQLite 保存权威请求事实与分组，ResultReader 负责报告；现有分组轴以输入/输出文本 token、system token、cache 为主。[分组实现](../../perf_benchmark/plugins/metrics/standard/groups.py) · [结果契约](../../perf_benchmark/pipeline/contracts/results.py) | 不能按图像像素、图片数、图片字节或视频帧数解释 P95/P99。图片 resize、抽帧、模型 processor、cache 状态、prompt/输出策略、失败和跳过分母还没有组成可复查的多模态实验条件。 |

**技术判断：**“一个数据集一个 Normalization”适合这七组已知且字段语义不同的数据集；每个 Plugin 固定来源 schema、版本/split、列映射、提示词策略、Turn 顺序与输出目标。共用 Loader、Arrow、BlobStore、Scheduler、Executor 和结果可靠通路。若两种以上插件出现相同的媒体资产生命周期/请求编码逻辑，或该逻辑掌握测量与资源不变量，应把那一小段公共机制放入 preparation/Executor Host，而不是复制进每个插件。不要建立万能字段猜测器、隐式 fallback 或一套并行结果存储。

## 数据集接入矩阵：每个 Normalization 具体负责什么

下表是**设计候选**，不是已实现的 Plugin。正式写映射前必须下载允许使用的固定版本样本、用现有 `dataset inspect` 看 Arrow schema/嵌套值/缺失比例，并核对官方数据卡与原评估脚本；受限或私有 split 无法取得时不声称支持。`dataset inspect` 当前只给候选与时间单位疑点，不自动生成映射。[离线负载说明](../offline-workloads.md)

| 候选 Plugin | 应固定的来源语义与请求转换 | 首要验收样本 |
| --- | --- | --- |
| `wildvision-bench` | 固定 `vision_bench_0617`（另一个 config 作为另一个明确条件）；原图 + instruction 顺序转 Chat 多部件；保存题目 ID、图像画像、来源 config；评价答案/参考回答只在质量工作流中使用。 | 500 条全量/缺图检查，同一数据版本与设置重复得到相同请求摘要；小样本真实服务收发。 |
| `visionarena-chat` | 固定 Chat 数据集协议与版本；逐会话展开 Turn，明确首图在后续轮次如何保留、原始 assistant 记录如何作为 recorded history，或另行使用 live continuation；原始会话 `tstamp` 只作会话来源时间。Battle 与 Bench 分开处理，不做别名。 | 单轮、多轮、缺图、不同 role、顺序、历史上下文与 image 重用；不得声称还原线上到达曲线。 |
| `mmmu` 与 `mmmu-pro` | 分别注册 Normalization；可在插件内部共享已证实相同的小型转换函数，但不同配置/题型和多图占位须有独立显式规则；记录学科、题型和图片数，固定 prompt 与答案选项格式。 | 多图/无图、占位顺序、vision-only 配置与输出上限；质量评价保持官方脚本独立。 |
| `mmbench` | 固定语言/split，明确是否展开 CircularEval；将同题重复标成重复条件，不混入独立样本分母。 | 同图多选项与重复旋转样本的缓存/分母一致性。 |
| `ocrbench-v2` | 仅对实际可取得且许可允许的 split 建适配；保留语言/场景，读取真实尺寸与字节，不按名称推断高分辨率。 | 高分辨率、异常格式、损坏图片、私有测试集不可访问时清楚失败。 |
| `mathvista` | 固定 split 与官方 `question`/`query` 提示词选择，保留原图与题目类型；输出长度作为独立实验参数。 | 图表/公式图、split 差异、答案参考与服务输出分离。 |
| `video-mme` | 先固定目标 endpoint 的视频协议：原视频上传、视频 URL，或确定性抽帧为有序图片，三者分别记条件；保留 fps、采样帧数、原/转换后尺寸、字幕与音轨策略。 | 同视频不同抽帧配置的身份隔离、上传大小与客户端开销、短/长视频、失败/跳过分母。 |

本项目的 [HF Datasets Loader](../../perf_benchmark/plugins/loader/hf_datasets/__init__.py) 和现有 `datasets`、PyArrow、`transformers`、`orjson`、可选 Pillow 应先复用。[依赖声明](../../pyproject.toml) 支持先做数据卡/schema/图像解码验证。对于小型首批固定样本，准备阶段生成标准 data URL JSON 可以贯通现有端到端路径；在宣称支持大图、高并发或整库前，要测准备耗时、BlobStore 体积、RSS、正文发送 CPU 与尾延迟。如果这些实测暴露重复 base64/多轮媒体的成本，再设计**一个**由 preparation 持有的媒体资产引用及 Executor 分段编码边界；不能让不同 Normalization 各自保有私有缓存和释放规则。该后续公共边界应在正式实现前与 Stage 责任对齐。

## 与成熟工具相比，取什么、保留什么

| 维度 | 本仓相对优势 | 当前落后处与该借鉴的成熟做法 |
| --- | --- | --- |
| 真实数据集入口 | Loader/Normalization/Selector 分责，来源可 pin 并离线准备；不需要为每个数据集重写压测执行链。 | AIPerf 直接提供 VisionArena 图文教程；vLLM `custom_image` 和 VisionArena 数据采样器已能形成有序多图请求。借鉴其预置 adapter、显式内容部件顺序与 endpoint 检查，同时避免 vLLM 内置 VisionArena 只取首轮的语义损失。[AIPerf](https://docs.nvidia.com/aiperf/tutorials/datasets-inputs/profile-with-vision-arena-dataset) · [vLLM](https://github.com/vllm-project/vllm/blob/main/docs/benchmarking/cli.md) |
| 可控合成场景 | ServeGen `mm-image` 已有来源算法 pin、图像目标 token/本地 processor 估值分离，主 Scheduler 可复用既有负载模型。[本仓实现](../../perf_benchmark/corpus/trace_servegen.py) | SGLang/EvalScope 的图像数量、宽高、格式控制以及 GuideLLM 的帧数/fps 与真实压缩字节/噪声条件更完整。应补一个离线图像场景配方，而不是把这些维度塞进 Scheduler。[SGLang](https://github.com/sgl-project/sglang/blob/main/docs/docs/developer_guide/bench_serving.mdx) · [EvalScope](https://github.com/modelscope/evalscope/blob/main/docs/zh/user_guides/stress_test/examples.md) · [GuideLLM](https://github.com/vllm-project/guidellm/blob/main/docs/guides/multimodal/synthetic_vision.md) |
| 测量与结果 | Rust HTTP、Attempt/Turn 事实、有界可靠交接、SQLite 单一权威和 unavailable 语义是可保留的优势；这些设计有利于同条件重测和故障追溯。[测量实现](../../perf_benchmark/plugins/metrics/standard/formulas.py) | 缺媒体画像与模态分组，因而现有“输入 token 长度相近”不能保证图像预处理工作量相近。GuideLLM/Omni 的媒体尺寸、字节、帧与跳过行展示值得借鉴；服务器内部 timing 只能以服务端明确返回/诊断来源标注。[GuideLLM](https://github.com/vllm-project/guidellm/blob/main/docs/guides/multimodal/audio.md) · [vLLM-Omni](https://github.com/vllm-project/vllm-omni/blob/main/docs/cli/bench/serve.md) |
| 能力评价 | 项目专注压测，没有把正确率伪装成性能指标。 | AISBench 与 EvalScope/VLMEvalKit 提供现成 OCRBench、MMMU、MMBench、MathVista、Video-MME 的题目处理和评分生态。若要质量/性能联合研究，优先复用其官方/成熟评价流程，并以相同模型、版本、prompt、输出参数和请求 ID 关联；不要在 Metrics Plugin 自写不等价的 judge/答案解析。[AISBench](https://github.com/AISBench/benchmark/blob/master/docs/source_zh_cn/get_started/datasets.md) · [EvalScope](https://github.com/modelscope/evalscope/blob/main/docs/en/user_guides/backend/vlmevalkit_backend.md) |

**不能直接横比工具报出的数值。**同一张图在 URL、data URL、预上传对象、抽帧方式之间有不同的网络/客户端负担；TTFT、visual token、失败分母、输出上限和 warmup/cache 条件也可能不同。跨工具验证应使用同一组规范化请求摘要、同一部署与模型、同一到达计划，并并列记录客户端 CPU/RSS 与请求级事实，先核对公式再比 P95/P99。

## 建议实施顺序与验收

1. **证据与选择（不改正式执行链）。** 下载可合法访问的固定 revision/config/split 小样本到本地；记录数据卡、许可、大小、SHA、字段、图片实际字节/尺寸、异常/缺失比例，并用 `dataset inspect` 检查。优先 WildVision-Bench 的 500 条固定图文集；若来源访问或许可阻断，就明确记录阻断并选择可获取的 MMMU validation 子集。这个阶段不推断自然到达率，不把数据集参考回答当目标生成长度。
2. **最小端到端。** 按既有注册约定加一个 `wildvision-bench` Normalization，固定显式设置，输出一个 Chat snapshot/Turn；经 Loader→Normalization→Selector→Executor→Metrics→Saver→ResultReader 跑通 10 条 mock 与可用时真实 vLLM/SGLang 服务。校验序号、请求正文内容部件、图像格式、来源 ID、失败行、usage 与 SQLite 结果。复跑同一固定输入验证请求摘要相同；没有真实服务时只声明 mock 通过。当前 `estimated_input_tokens` 是非空 `int32`，该步须明确记录其来源和局限，不把“文本 token + base64 token”宣称为模型输入 token；此阶段只验收请求链路，不发布按输入 token 归一化的性能结论。
3. **画像和分组。** 在准备阶段计算 body-free 的图像数、像素/宽高、编码字节、格式及“来源/估算/未知”；同时给多模态 `estimated_input_tokens` 明确的文本部分与视觉部分可用性语义，必要时受控修改其非空契约，避免伪造总 token。需要跨 Turn/Attempt、Metrics、SQLite、ResultReader 的受控纵向修改时同步更新契约、公式目录、版本和文档。保留服务端 usage 为正式 token 真值，不把本地 processor 估值混入同一列。按图像数/尺寸/字节分层比较 TTFT/E2E，并保留失败与 unavailable 分母；这一阶段先于“大规模多模态性能结论”。
4. **多轮与场景扩展。** 再接 VisionArena-Chat 的单图多轮，分清 snapshot、recorded 和 live；为同一会话历史图像保留一次来源身份。MMMU、MMBench、MathVista、OCRBench v2 逐个按固定来源语义接入。图像数量/分辨率实验需和原图套件分开，不改写原基准后还称其为原数据集。Video-MME 在目标服务视频协议、帧抽样和服务端结果字段确认后实现。
5. **测量验收。** 与同条件文本基线及已有图像合成方案交替运行，记录准备时间/磁盘量、客户端 CPU/RSS、实际 offered/admitted/completed、队列峰值、HTTP 失败、TTFT/E2E 尾延迟及服务端诊断。只在事实显示客户端未成为瓶颈且结论可重复时扩大样本；不要通过放宽指标定义或丢弃失败事实获得“性能提升”。

## TypeSafe 的限定用途

在未知数据集的**离线勘查**中，现有 `datasets`/Arrow 先枚举列、嵌套路径、类型和少量脱敏样本；TypeSafe 的 `Choice` 可从**已枚举候选**中建议哪个字段是问题文本、图像资产、会话 ID 或时间戳，包含“无匹配”，显示概率及来源证据，由人审核后写成明确的 Normalization。这个模式符合 TypeSafe 官方的[代码控制工作流](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)与[候选值选择后由代码复制原值](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook.md)。先用这七组数据集的已知映射与反例建立标注集，测建议准确率、漏报和人工复核率；没有证据显示有收益前，不增加运行依赖或配置层。

已知官方 schema、图片 bytes、MIME、帧顺序、时间单位、OpenAI JSON/SSE、请求 ID、token usage、指标公式与 SQLite 必须由确定性代码校验。TypeSafe 不能猜视觉 token、补写缺失 usage、选择重试/取消或在请求热路径逐条调用。其输出即使类型化也是**建议**，不进入正式测量事实。

## 本报告的未验证边界

未下载 VisionArena 等来源到本机核对实际 Arrow schema，也未确认用户当前 HF 访问许可；OCRBench v2 的私有部分尤其不能当公开可用。未跑真实 vLLM/SGLang、多模态视频 endpoint、各工具相同负载对照，也未证明任何建议会带来速度提升。本报告中的 Plugin 名称、优先级和公共媒体边界是设计判断；上文引用的源码与官方链接分别支撑“当前事实”和“上游事实”。实现前应先按项目约定对齐每个 Plugin 的责任、设置、替换路径及 Host 不变量。

本次仅新增报告文件，没有修改产品代码。核对了 62 个文档链接，其中仓内相对链接全部存在；`uv lock --check` 通过。定向运行图像/音频 snapshot 测试和含图像内容的 mock 端到端测试，各 1 项通过。`uv run pytest` 全量为 **1193 passed、47 skipped、3 failed**；失败分别是 Live TUI 终端恢复两项和 Observation 公共回调一项，涉及的生产/测试文件在本次调查前已处于未提交修改状态。本报告不把全量测试描述为通过，也未修改这些并行工作文件。
