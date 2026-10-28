# vLLM 0.29：缓存验证前置源码审查

本节是实际镜像配置/接口源码审查，不是缓存效果结论。来源固定为官方v0.29.0对应commit98dff2a81d747d1dba01a47f939f48c3526d4206；公开原文与SHA在.scratch/real-serving-2026-10-28/vllm-cache-offline/provenance.json，Responses三份原文复用vllm-responses-offline。root从实际安装镜像捕获18文件，source文本重算SHA及官方版本比对全部18/18一致，见remote/20261027T194239938209.json与vllm-image-source-verified/comparison.json。独立先前实际envs.py也与同tag一致。源码审查阶段未向服务发HTTP、改部署或改生产代码；后续Observation运行单独留档，不混为缓存效果。

## 建议的明确启动差异

实际镜像已核验一致，cache-on相对cache-off应记录三项差异：

- --no-enable-prefix-caching替换为--enable-prefix-caching。
- 增加--enable-prompt-tokens-details，令Chat实际响应有机会报告cached_tokens。
- 增加环境VLLM_SERVER_DEV_MODE=1，注册实验需要的/reset_prefix_cache接口。

保持已验证的VLLM_WSL2_ENABLE_PIN_MEMORY=1及其他计算参数。无需额外--mamba-cache-mode align；不设置all、不关闭hybrid manager、不修改block size来追求正命中。以上是验证必需的缓存/可观测性/控制接口设置，不再称“整个启动命令只变一个参数”。未执行任何启动修改。

实际镜像ChatCompletionRequest在protocol.py272–273明确ignore_eos默认False、min_tokens默认0。因此请求未给这两项时，不存在该API默认强制最少128输出；若某工具显式发送min_tokens128或ignore_eosTrue，仍以其真实payload为准，不能用服务默认值掩盖覆盖。

## Qwen3.5 hybrid与V2

官方model_executor/models/qwen3_5.py声明IsHybrid，构造器332–336明确拒绝all模式。VllmConfig在model.is_hybrid时调用HybridAttentionMambaModelConfig；后者转交MambaModelConfig。该函数在enable_prefix_caching且mamba_cache_mode为none时设置align，并要求chunked_prefill为True。默认block size也由模型/平台对齐，不应猜一个大小强制覆盖。[模型配置](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/model_executor/models/config.py#L622-L649)、[Qwen3.5](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/model_executor/models/qwen3_5.py#L332-L336)

v1/worker/gpu/model_states/mamba_hybrid.py的MambaHybridModelState有明确V2 align状态迁移/预拷贝路径，支持该配置的源码意图；这不是当前Windows GPU上缓存生效或内存足够的证据。[V2状态路径](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/v1/worker/gpu/model_states/mamba_hybrid.py#L77-L106)

实际启动后仍须健康、有效配置/日志确认prefix及align、无OOM/配置拒绝，并有none正命中。任何一项缺失就如实失败或indeterminate，不强开不支持模型。

## Cached usage与salt路径

launchers/cli_args.py的enable_prompt_tokens_details默认False，通过统一CLI注册循环生成--enable-prompt-tokens-details；generate/api_router.py把该值传入Chat/Responses服务。Chat的_make_prompt_tokens_details在False时直接返回None，所以prefix开启本身不能保证Chat缓存用量可观测。[CLI](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/entrypoints/launchers/cli_args.py#L132-L133)、[Chat门控](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/entrypoints/openai/chat_completion/serving.py#L90-L108)

Responses的ResponseUsage构造直接给input_tokens_details.cached_tokens=context.num_cached_tokens；但若协议终态错误，该usage能否进入正式事实必须单独核对，不能因源码有字段就宣称客户端已观测。[Responses usage](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/entrypoints/openai/responses/serving.py#L905-L918)

两种API schema均声明cache_salt；Responses普通消息路径把request交给online_renderer.preprocess_chat，Chat也经online renderer。renderer将cache_salt作为prompt_extras交给渲染层；V1 Request保存salt，kv_cache_utils在首block的额外hash键中加入salt。它们支持“参数被设计为隔离hash”的解释；实际效果仍以同协议none/salt对照为准。[渲染转交](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/renderers/online_renderer.py#L426-L435)、[hash键](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/v1/core/kv_cache_utils.py#L604-L612)

## Reset接口

launchers/api_server/routers.py只在VLLM_SERVER_DEV_MODE为真时注册dev routers；serve/__init__.py在该组挂载dev.cache.api_router。该路由的POST /reset_prefix_cache返回HTTP200 JSON success布尔；success=false可表示仍有blocks被运行请求等持有，不能只凭200继续。[注册条件](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/entrypoints/launchers/api_server/routers.py#L34-L37)、[reset实现](https://github.com/vllm-project/vllm/blob/98dff2a81d747d1dba01a47f939f48c3526d4206/vllm/entrypoints/serve/dev/cache/api_router.py#L20-L45)

现有validation helper已要求reset前后running/waiting gauge齐全且全零，并严格拒绝JSON success=false；不重试、不改用另一reset路径。

## Responses已确认的协议障碍

固定tag及实际镜像一致源码中，length会生成status=incomplete，而流生成器末尾无条件包装response.completed事件；序号包装/后台存储路径没有改写event type。随后root唯一同输入cap32外部探针在responses-vllm-terminal-probe-once/terminal-diagnostic.json实际观察到response.completed配response.status=incomplete，原因为max_output_tokens；error字段未出现。当前严格type/status校验应保持ProtocolError，不能为缓存矩阵放宽成兼容成功。原43项正式记录只观测HTTP200后ProtocolError、32非文本事件及usage缺失；探针是独立外部证据，不回填原Run。

随后若需要修复“有效usage在协议错误前丢失”，也应保持失败状态与缓存usage可观测性分开。即使usage完整，失败的协议Run不能冒充transport通过或完整缓存功能验收。预算16的Responses48矩阵预期仍为条件性，不能擅自换预算、prompt、协议或服务版本跑到通过。

first_turn_prefix仅改变首条user，system/template共有前缀可能在vLLM残留非零cached_tokens；按相对none减少及同scope后续增长判断。SGLang本正文的零不能当vLLM预期固定值。没有正基线或缺usage保持indeterminate，不借服务counter填零，也不以TTFT推断缓存。
