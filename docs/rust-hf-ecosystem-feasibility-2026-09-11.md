# 全 Rust 重写的 Hugging Face 生态可行性

核查日期：2026-09-11。本文是依赖与契约可行性研究，不是重写实现或兼容性验收。当前环境由主调查确认：Transformers 4.57.6、Tokenizers 0.22.2、Datasets 5.0.1；外部版本化说明以 Transformers 4.57.1 为相近版本证据，`main` 文档只用于生态调查，不代表当前安装版本行为。

## 结论

项目可以实现运行时不依赖 Python 的 Rust 版本，但目前不能承诺现有输入能力无损替换。HF Tokenizers 本身提供 Rust API；HF Hub 文件访问也有 Rust 客户端。真正需要额外实现并持续维护的是 Transformers 的 tokenizer 配置与 chat-template 语义，以及 Datasets 的数据集发现、配置、split、features、缓存和磁盘目录解释。没有证据表明这些能力可由一个现成 Rust 库完整替换。

这不是必须重写 Transformers 的模型推理能力：当前项目没有调用模型推理或 AutoProcessor。也不能将 PyO3、嵌入解释器或 Python 子进程算作运行时全 Rust。

## 当前实际使用范围

- [ModelTokenizer](../perf_benchmark/core/tokenization.py#L36) 使用本地 `AutoTokenizer.from_pretrained(local_files_only=True, trust_remote_code=False, use_fast=True)`，并拒绝最终得到的非 fast tokenizer。
- 同文件第 43–76 行使用不添加特殊 token 的 encode、无 padding/truncation 的批量计数、保留特殊 token 且不清理空格的 decode、`get_chat_template`、`apply_chat_template` 和词表减特殊 token ID。模板输入含 messages/tools，选项包含 add_generation_prompt 和 enable_thinking。
- [HF Loader](../perf_benchmark/plugins/loader/hf_datasets/__init__.py#L150) 使用 `load_dataset` 或 `load_from_disk`，要求单 Dataset；`load_kwargs` 仍开放透传，具体限制见该文件和 [配置说明](../examples/config-reference.yaml#L128)。JSON 对象输入另走 generator 与 Datasets Json features。

因此，Rust 评估对象是这些调用的实际语义，不是整个 HF Python 生态。

## 能力与风险

| 能力 | Rust 路径 | 必须保留或确认的边界 |
| --- | --- | --- |
| 文本编码、解码、批处理 | 官方 Tokenizers Rust crate | 检验完整 token IDs，不只比较数量；配置中的特殊 token、padding/truncation 开关不能丢失 |
| 加载 tokenizer.json | `Tokenizer::from_file` | 不等于 AutoTokenizer 的模型类选择和外部配置处理 |
| SentencePiece 等原始模型文件 | 需要适配对应格式和转换语义 | 最终 is_fast 不证明加载过程未使用 Python 转换 |
| Chat template | MiniJinja 为可行候选 | 配置发现、模板选择、特殊变量、方法、JSON/空格和函数行为均需对照 |
| Hub 文件与 metadata | 官方 hf-hub Rust crate | Hub API 不实现 Datasets builder；认证、revision、cache/offline 行为应明确配置 |
| Parquet / Arrow / CSV 等文件 | Apache Arrow Rust 生态 | 文件可读不代表 HF features、split 和数据顺序等价 |
| HF dataset ID 与配置 | Hub metadata + 自己的 Loader 策略 | configs、data_files、split 表达式、features 和开放 kwargs 是主要维护成本 |
| load_from_disk | Arrow 读取 + HF 目录元数据解释 | 必须尊重分片顺序和字段语义；不应 glob 全部 Arrow 文件后直接拼接 |

Tokenizers Rust 文档明确提供从文件/bytes 构造 tokenizer 的 API，说明旧 from_pretrained 要求 tokenizer.json 并建议文件下载由独立 Hub 客户端负责。[Tokenizers API](https://docs.rs/tokenizers/latest/tokenizers/tokenizer/struct.TokenizerImpl.html)

Transformers 4.57.1 的 fast tokenizer 源码既可以直接读取 tokenizer.json，也可以实例化 slow tokenizer 后转换，或使用 SentencePiece/tiktoken 转换路径；随后还会应用新增/特殊 token 等配置。因此“现在要求 fast，所以读 tokenizer.json 就百分之百等价”不成立。当前拒绝 remote code 则意味着无需为了保持现状支持任意 Hub Python 自定义类。[官方 fast tokenizer 源码](https://raw.githubusercontent.com/huggingface/transformers/v4.57.1/src/transformers/tokenization_utils_fast.py)

HF 的模板文档明确提醒：Python 方法、布尔/空值及 dict/list 渲染在非 Python Jinja 实现中可能不同，并定义特殊 token 变量、raise_exception 和 strftime_now 等能力。MiniJinja 接近 Jinja2、支持自定义函数和 filters，但不承诺复制整个 Python 环境。应对已支持模板验证渲染字节与 token IDs，特别是 tools、空白、Unicode、enable_thinking 和特殊 token。[HF 4.57.1 模板说明](https://huggingface.co/docs/transformers/v4.57.1/en/chat_templating_writing)、[MiniJinja 官方文档](https://docs.rs/minijinja/latest/minijinja/)

hf-hub 官方 Rust 项目提供文件下载和仓库查询等功能；其当前 main 文档展示的 API 与历史版本已有变化，实施必须锁定版本并核查认证、缓存与环境变量语义。它解决 Hub 访问，不负责生成 Dataset。[hf-hub 官方仓库](https://github.com/huggingface/hf-hub)

Datasets 加载契约还包括数据文件映射、split 切片/百分比舍入、features 与离线缓存；Hub README YAML 可定义 configs 和 split 对应文件。这些关系不是 Parquet reader 能自动恢复的。[Datasets 加载说明](https://huggingface.co/docs/datasets/main/en/loading)、[Hub 手动配置](https://huggingface.co/docs/hub/datasets-manual-configuration)

Datasets 的 save/load 源码按 state 中的 `_data_files` 顺序读取，并恢复 dataset info、split 和格式元数据；这是独立于 Arrow 物理格式的目录协议。Rust 有 Arrow 实现，但读取已有 HF 目录仍需要显式支持范围和 fixtures。[Datasets 目录源码](https://raw.githubusercontent.com/huggingface/datasets/main/src/datasets/arrow_dataset.py)、[Apache Arrow Rust](https://arrow.apache.org/rust/arrow/index.html)

## 决策前应完成的验证

1. 将现有输入契约列为支持清单，尤其是开放 `load_kwargs`。若改为有限 typed 配置并删除部分功能，应明确这是产品范围变更，不能宣称无损重写。
2. 对当前本地 tokenizer 资产运行 Python/Rust 对照：加载结果、完整 token IDs、decode、普通 token ID 集、模板选择及聊天 token IDs。静态存在 tokenizer.json 只是有利条件；缺模板和不被当前 Transformers 识别的类名也不能计作已支持模型。
3. 使用带多 config/split、嵌套 JSON、nullable 字段、多分片及保存目录的数据 fixtures，对照行数、顺序、字段类型与 payload。离线缓存和 revision 另行验收。
4. 以上通过后才能决定“当前产品能力全 Rust”可否完整覆盖。若要求任意 HF Datasets/AutoTokenizer 参数与未来模型自然可用，当前证据不足以支持全 Rust 无损替代的承诺。

## 本次小范围验证

主调查使用现有 Python bindings 调用 Rust Tokenizers 后端验证：本地六份 tokenizer.json 均能直接加载；除 glm-5 的 ModelTokenizer 加载失败外，其余五份在五条合成文本（英文、中文、空白、特殊 token、emoji/组合音符）上的 IDs 与原始 Tokenizers encode(add_special_tokens=False) 一致。这支持普通文本编码有直接复用路径，不证明全部输入或配置等价。

现有 Python `encode_chat` 的单 user hello 样例中，deepseek-v3、deepseek-v3-1、qwen3-5 成功；deepseek-v3-2、deepseek-v4 抛出 ValueError，glm-5 在加载阶段抛出 ValueError。因此不能将六个目录都计作当前聊天支持。qwen3-5 的模板实际包含 namespace、tojson、startswith/endswith、类型 tests 和 enable_thinking；不能用简单字符串拼接取代。

本次仅新增调查文档，没有修改运行代码。上述测试没有构建独立 Rust 程序，没有验证 MiniJinja 的聊天结果一致性，也没有验证 Rust 数据加载。全 Rust 运行且覆盖当前明确用例有可行路径；完整保留开放 HF 加载和所有 AutoTokenizer 行为尚未证明。
