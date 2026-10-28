# AISBench 原始矩阵输出策略：离线审计

2026-10-28。结论：已审计的AISBench原始请求使用 **max-only / server-default** 策略，正文有`max_tokens=128`，没有`ignore_eos`、`min_tokens`、`min_new_tokens`或`min_length`。不能把字段缺席写成显式False，也不能据此猜被测服务默认值。

初次核查覆盖已落盘15组/240请求；最后vLLM `r02-gsm8k-c4-aisbench` 完成后，仅离线补齐其16条。最终为 **SGLang8组+vLLM8组、16份native config、256份原生方法payload**，全部符合结论。native导出的完整config与对应adapter config在model/stream/max_out_len/generation_kwargs字段完全相同；没有改动原矩阵和冻结adapter。

## owning source 与实际构造证据

| 文件 | 行号 | 事实 |
| --- | --- | --- |
| 仓库 `benchmarks/cross_tool_runners/evalscope_aisbench.py` | 137–177 | AIS配置只有temperature0及chat_template_kwargs.enable_thinking=false，max_out_len128；没有EOS或最小输出长度参数。 |
| 外部 `ais_bench/benchmark/models/api_models/base_api.py` | 107 | generation_kwargs直接保存，没有合并一套隐式采样默认。 |
| 外部 `ais_bench/benchmark/models/api_models/vllm_custom_api_chat.py` | 101–133 | 原get_request_body复制上述kwargs，加max_tokens/model/stream/messages/include_usage，不加min或ignore。 |
| 外部 `base_api.py` | 245–255、285 | 构造后直接交给stream_infer，作为json=request_body POST，无再次注入采样字段。 |

外部源码根为 `/Users/zcw/Desktop/workspace/benchmark/`。为避免正在进行的正式矩阵受AIS顶层导入torch/全部local-model模块影响，诊断只用stdlib直接编译、调用**未修改的原async方法AST**；ROLE_MAP也取原源码字面值，model/stream/generation_kwargs和每条输入来自冻结config/fixture。没有重写算法、导入框架、模型加载、GPU或HTTP，也没有运行测试。这是原生方法级payload证明，**不是HTTP抓包或完整框架实例化的证明**；constructor和后续发送路径通过只读源码核实。

最终完整证据在 `.scratch/real-serving-2026-10-28/ais-output-policy-audit/native-builder-proof-256.json`：逐case保存adapter/native config与源数据SHA，每条保存canonical payload、messages指纹和实际键列表，不复制输出正文。原240请求的 `native-builder-proof.json` 保持原样，新文件记录其SHA。

## 指纹与边界

| 对象 | SHA-256 |
| --- | --- |
| 原 `vllm_custom_api_chat.py` | `48cc1a9d2c831c2d9d5d56684a1161dc8e10f1fc0b852cf26cb93170a8e820c4` |
| 原get_request_body完整源码片段 | `2d35daeaef41ae5c441beb4fe2bad667bb6cb0b4f8794893c61d36ce9356a549` |
| 原 `base_api.py` | `5e8f0a952f3f618ae29049be8144ce7752c66d899a00ccdf474e73d0bb0cb02e` |
| 仓库AIS/EvalScope adapter | `ae14368a22ac0b6f65535a1d6b43cebfbfb58247c79818f92942e671412e7cd5` |
| 既有AIS平台shim `sitecustomize.py` | `539cb1a92076d6ef41d980f2cb84d88b675297972edd1dfecdcd3d396a8eeac2` |

这排除了所审计原配置、原builder及直接发送路径中的隐式min/ignore注入；不证明服务的实际EOS策略或每次响应都到128 tokens，也不替代native usage。未发现需要因本项证据给AIS追加对照轮的理由；GuideLLM已发现的显式ignore_eos=true属于另一条adapter问题，不能外推到AIS。

主代理另提供了当前实际服务的默认规则，使unset字段的**服务端默认定义**可闭合：SGLang `remote/20261027T195743034179.json` 是当时实际OpenAPI，ChatCompletionRequest和CompletionRequest均定义ignore_eos=False、min_tokens=0；vLLM `remote/20261027T194239938209.json` 的实际镜像快照及 `vllm-image-source-verified/comparison.json` 证明ChatCompletion protocol源SHA `8a1f1138f79557aa5b5add12e81b9745fd5e286fa35f0502a97f2a377d41665b` 与固定0.29源码相同，其字段默认也是False/0。以上路径均相对`.scratch/real-serving-2026-10-28/`。这是实际schema/源码默认规则证据，绝不把schema、AST构造或默认值叫作HTTP抓包，也不把客户端正文改写成显式发送False/0。
