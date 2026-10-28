# 原矩阵输出策略离线审计：AIPerf / vLLM bench / SGLang bench

范围为已完成的原SGLang与原vLLM矩阵；每矩阵、每工具8case，即3工具×8case×2矩阵，共48case。读取工具自身raw-export中已构造的payload（不是网络抓包）、native参数、CLI/fixture及原manifest中的源码SHA；不发HTTP、不导入重框架、不做GPU测试、不改冻结文件。不能因为输出刚好128就宣称策略相同。

| 工具 | 直接证据 | 输出策略结论 |
| --- | --- | --- |
| AIPerf | 每矩阵8case/128条，共256条原生profile_export_raw.jsonl已构造payload | 全部max_completion_tokens=128；没有ignore_eos、min_tokens、min_new_tokens、min_completion_tokens或min_length |
| vLLM bench | 每矩阵8case，共16case保存的parameters及相同SHA原生builder | ignore_eos=False；extra_body仅max_tokens128、temperature0、thinkingfalse，未含强制最小输出/忽略EOS字段 |
| SGLang bench | 每矩阵8case，共16case native CLI、原fixture及相同SHA原生builder | 全含--disable-ignore-eos；fixture max_tokens128，无强制最小输出字段；实际builder以not args.disable_ignore_eos生成ignore_eos=False |

AIPerf保存的请求体没有强制长度项，不等于已独立验证所有服务端默认值；服务端ignore_eos默认False由实际服务schema/参数证据另行确认。vLLM builder原先写max_completion_tokens=output_len，再合并extra_body中的max_tokens128，两者均128，不是最小输出要求。SGLang同样保留预算而不要求一定生成满额。没有使用“实际输出128”倒推策略。

后续已核验实际vLLM0.29镜像ChatCompletionRequest：ignore_eos默认False、min_tokens默认0，protocol.py SHA为8a1f1138f79557aa5b5add12e81b9745fd5e286fa35f0502a97f2a377d41665b；镜像原文与固定官方commit一致。证据为remote/20261027T194239938209.json及vllm-image-source-verified/comparison.json。这闭合vLLM服务上“客户端未发送这两字段时”的默认规则；不能覆盖某工具实际发送的min_tokens128/ignore_eosTrue，也不把vLLM schema冒称SGLang服务schema。

本轮确认AIPerf256条已构造messages都为单条user字符串。每case16条prompt的SHA256多重集与对应inputs-thinking-off/random.json或gsm8k.json完全一致；没有相对冻结输入的重复或遗漏。原SGLang矩阵四个C1导出顺序相同，四个C4的raw-export顺序不同但多重集相同；原vLLM矩阵的逐case顺序标记另保存在其审计JSON。此顺序是导出记录次序，不据此推断发送次序。

三个实际builder当前源码均匹配原case保存的source_files SHA：

```text
AIPerf src/aiperf/endpoints/openai_chat.py
61b913f6c7836169816998b89eb758f72710048b30a8993b33528cf4b9d9e147
vLLM vllm/benchmarks/lib/endpoint_request_func.py
e9ab4df19c5d89e1b73f116b4e21f2cc6c7da077266367c4b1b2bd7e015fda59
SGLang python/sglang/benchmark/serving.py
852c7d3076f58fc1e96f65021ce26b3a1dfd2b5839f1487f20fa18a8019b9935
```

AIPerf与vLLM bench来源为本次使用的无Git元数据本地快照，不能冒称其源码等同任意已发布版本。SGLang benchmark来源commit为cb55d77d37c5f982e75edfd7f4a016f6a6ad35a1，和服务镜像身份分别保存。

证据：.scratch/real-serving-2026-10-28/native-output-policy-audit-sglang.json与native-output-policy-audit-vllm.json，含每case原command/raw导出SHA、精简policy、expected/actual prompt hashes及源码一致性。脚本audit_native_output_policy.py仅使用标准库；没有为vLLM/SGLang合成请求体冒充实际wire，也没有把raw-export称为真实网络抓包。两份均为原矩阵完成后的只读后审，不覆盖旧报告。
