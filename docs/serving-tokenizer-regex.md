# 服务 tokenizer：Qwen3.5 预分词正则

同一批 16 条随机输入有三个分开的历史事实，不能合成一个数：

| 来源 | 随机 16 条 | GSM8K 前 16 条 | 含义 |
| --- | ---: | ---: | --- |
| 服务 usage | 8529 | 1212 | 当时 SGLang / vLLM 实测。正式结果保留这个数 |
| 本地文件规则，thinking-off 模板 | 8192 | 1212 | `tokenizer.json` 直接分词，以及关闭 thinking 的本地模板 |
| SGLang bench 原生输入字段 | 8160 | 1180 | bench 自己的输入统计。逐请求服务 usage 仍是 8529 / 1212 |

8160 不是 8529，也不是 8192。比较适配器把官方字段、服务 usage 和本地模板分列保留，不把其中任何一个写成另一个。这次 pin 不改这些历史数。

## 原因

Qwen/Qwen3.5-4B 的 `config.json` 是 `model_type: qwen3_5`。`tokenizer_config.json` 把 `tokenizer_class` 写成 `Qwen2Tokenizer`，发布的预分词正则含 `\p{M}`。Transformers 5.12.1（SGLang 0.5.20 镜像）和 5.16.1（vLLM 0.29.0 镜像）按这个类名重建 tokenizer，用没有 `\p{M}` 的 `Qwen2Tokenizer` 常量覆盖文件正则。只改 `trim_offsets` 仍是 8529；把文件正则放回去就是 8192。最小例子是「แง่」。上游修复是 [transformers#49116](https://github.com/huggingface/transformers/pull/49116)（2026-09-28 合入 `a4fe1d5bde6fd245899d9b0486d2dc25b76f90c7`）：`qwen3_5` 等模型类型列入 `MODELS_WITH_INCORRECT_HUB_TOKENIZER_CLASS`，`AutoTokenizer` 改用 `Qwen3_5Tokenizer`。该类常量含 `\p{M}`，与这份 `tokenizer.json` 的正则一致。5.18.0 起带有这份路由；5.16.1 还没有。`qwen3_5_text` 到 5.21 仍不在该集合里。Qwen3.5-4B 根配置是 `qwen3_5`，服务要加载这个根目录。

本地 4.57.6、5.19 和 5.21 对同一批冻结输入的计数都是 8192。本仓库客户端 lock 已是 Transformers 5.21.0、tokenizers 0.23.3，不需要再改客户端来迁就坏掉的服务正则。

## 版本

| 位置 | 之前 | 新服务 pin |
| --- | --- | --- |
| SGLang | 0.5.20 镜像，Transformers **5.12.1**，tokenizers **0.22.2** | 0.5.22 声明 Transformers **5.19.0**、tokenizers **0.23.2** |
| vLLM | 0.29.0 镜像，Transformers **5.16.1**，tokenizers **0.23.2** | 0.32.0 的约束是 `transformers>=5.16.1,<5.20`，安装 **5.19.0** |
| 本仓库客户端 | Transformers **5.21.0**，tokenizers **0.23.3** | 不改 |

精确 pin 写在 [deploy/serving/qwen35-tokenizer.requirements.txt](../deploy/serving/qwen35-tokenizer.requirements.txt)：`transformers==5.19.0`。它落在已含 #49116 的 `>=5.18,<5.20` 里，也是 SGLang 0.5.22 的上游声明，并且 vLLM 0.32 允许。tokenizers 版本跟着引擎走；丢掉 `\p{M}` 的是 Transformers 的类重建，不是 tokenizers 包本身。

历史校验脚本 `benchmarks/real_serving_validation_2026_10_28/launch_vllm*.ps1` 继续指向当时的镜像摘要。那些摘要对应的实测仍是 8529。

## 安装与撤回

在**新**的、约束允许 5.19.0 的引擎环境里、进程启动前执行：

```bash
pip install -r deploy/serving/qwen35-tokenizer.requirements.txt
```

SGLang 直接使用已经声明 `transformers==5.19.0` 的 0.5.22，不要在 0.5.20 镜像上叠这个 pin 冒充上游组合。vLLM 使用约束包含 5.19.0 的发布（0.32.0），再安装上述文件。撤回时卸掉覆盖，装回该引擎自己声明的 Transformers（0.5.20 是 `==5.12.1`，历史 vLLM 0.29 镜像是 5.16.1），然后重启。不要改已有 Run、SQLite、Parquet 或已发表对照表里的 8529。

## 同条件复验

这次变更只固定依赖 pin 和本地文件规则断言。服务 usage 的同条件确认留给 QA：

- 同一模型文件、thinking-off 渲染、同一 16 条随机 cohort（或 Eng 允许的固定等价集）
- 比较**新的**服务 usage 合计和本地文件规则合计
- 历史这批输入的本地合计是 8192；输入若变了，引用当次实测的两个合计，不要写成固定的 8192
- SGLang bench 的 8160 仍单独一行
- 显存只够一台引擎时，记录实际用的是 SGLang 还是 vLLM

`tests/core/test_qwen35_file_rule_tokenizer.py` 只检查客户端 5.21 的 `AutoTokenizer`：错误的 `tokenizer_class: Qwen2Tokenizer` 仍会路由到含 `\p{M}` 的正则，并且「แง่」的 token id 与 `tokenizer.json` 一致。它不读取、不改写历史 8529。
