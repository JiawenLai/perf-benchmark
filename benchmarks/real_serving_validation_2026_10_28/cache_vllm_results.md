# vLLM 0.29.0 缓存与真实E2E结果

Qwen3.5-4B、RTX4070 Ti SUPER 16GiB，真实cache-on容器为`b5416a515191bdbd5bb793e41a34a5fd5e2cefe5b9d410724af5ea569f3e0010`。实际Docker证据确认prefix caching、prompt tokens details、DEV1及WSL pin memory开启；mamba沿用默认align。执行使用冻结native SHA`6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72`、artifact22 / measurement v13。Chat和Responses各一次6 Run / 12 Trial / 48正式请求；没有推理重跑。

**Chat有一处验证流程的来源记录错误：执行前绑定断言失败后，外层流程错误地继续了Chat，因此原manifest/report的deployment_id仍为`PENDING_ROOT_CACHE_ON_GO`。这不是产品缺陷。原正式事实、SQLite、Parquet及pending字段均保留，未静默补写。独立`deployment-attestation.json`记录真实部署、root独占窗口与实际Docker端口映射证据，并封存158个原产物SHA。Chat的服务归属由这份事后佐证建立，不能称原始metadata已经正确绑定。Responses和gate在执行前已绑定完整真实ID。**

每个case前，helper实际检查原生running/waiting齐全为0，并执行`POST /reset_prefix_cache`，要求HTTP200且`success=true`；两个Trial之间不reset。并发1，固定同一system和long user正文，输出预算16，未为通过而改EOS、正文或预算。表格为正式Attempt的`usage.cached_tokens`；Turn逐项相同。两个数组依次为Trial1/Trial2，每数组四个请求。两个协议的下列数值虽相同，来自独立正式请求。

| scope / mode | Chat cached tokens | Responses cached tokens |
| --- | --- | --- |
| cross_cycle / none | [0,1584,1584,1584]；[1584,1584,1584,1584] | [0,1584,1584,1584]；[1584,1584,1584,1584] |
| cross_cycle / salt | [0,0,0,0]；[0,0,0,0] | [0,0,0,0]；[0,0,0,0] |
| cross_cycle / first_turn_prefix | [0,0,0,0]；[0,0,0,0] | [0,0,0,0]；[0,0,0,0] |
| same_cycle / none | [0,1584,1584,1584]；[1584,1584,1584,1584] | [0,1584,1584,1584]；[1584,1584,1584,1584] |
| same_cycle / salt | [0,1584,1584,1584]；[0,1584,1584,1584] | [0,1584,1584,1584]；[0,1584,1584,1584] |
| same_cycle / first_turn_prefix | [0,2112,2112,2112]；[0,2112,2112,2112] | [0,2112,2112,2112]；[0,2112,2112,2112] |

Chat全部48请求成功，HTTP200、text、finish_reason=length。完整请求级usage与none正命中支持：salt跨cycle隔离、prefix跨cycle减少、同cycle后续复用及新Trial边界。这里same-cycle本来允许不同Session共享，不能解释为每Session隔离。prefix只修改首条user而不改system，本正文中跨scope恰好为0，并不证明其他输入的公共system/template前缀也永远为0。

Responses全部48请求HTTP200后保持**failed / ProtocolError**，finish_reason=incomplete、incomplete_reason=max_output_tokens、response_error=None。实际独立终态诊断已经证实上游发出event=response.completed而response.status=incomplete，且error字段缺席；None不能改写为明确null对应的False。新native保留有效usage和标量，同时继续严格拒绝协议矛盾。本矩阵为text输出，各请求usage和cached tokens完整保留；六个cache_effect_status均为indeterminate，因为transport失败。表中命中模式仅为失败请求的已观察事实，不能把它升级为Responses协议或完整缓存功能验收通过，也不能用其替代Chat成功证据。

两协议无marker的实际prompt_tokens均2110；Chat marker输入2123–2127，Responses marker输入2123–2126。实际completion_tokens均16。TTFT或服务counter没有被用于证明缓存命中，缺失值没有补0。本轮只验证效果和覆盖，不作延迟/吞吐排名。

| case | Chat Run | Responses Run |
| --- | --- | --- |
| cross_cycle / none | run-1228f4c07993 | run-1a96c3ac4dff |
| cross_cycle / salt | run-e81c8ee56e82 | run-cbcfa2966e69 |
| cross_cycle / first_turn_prefix | run-2e1996874d04 | run-b1700d659e16 |
| same_cycle / none | run-e7d932462174 | run-cc979c52e069 |
| same_cycle / salt | run-3203e2abd442 | run-6dc31ad6a23e |
| same_cycle / first_turn_prefix | run-4a012084018e | run-f5b833ec0074 |

既有真实E2E gate独立执行恰好一次：health200后1warmup+1正式请求，`1 passed in 4.87s`。gate验证准备与可靠结果合同，不是额外缓存效果证明。全部HTTP结束后保存原生running=0 / waiting=0、HTTP200的空闲快照并立即释放窗口给最终正常部署；后续没有追加本轮HTTP请求。

证据根目录`.scratch/real-serving-2026-10-28/`：

- `cache-vllm-chat-6741-v13/`：原manifest、real-cache-results.json、每case正式ResultReader/SQLite/Parquet、metrics/reset；另有deployment-attestation.json，原pending不变。
- `cache-vllm-responses-6741-v13/`：执行前deployment-binding.json，以及独立48失败请求的正式事实/usage。
- `vllm-cache-combined-summary.json`：仅从两份正式导出派生的汇总，不是第二套事实源。
- `vllm-real-e2e-gate-6741-v13/`：gate.log/xml、正式SQLite/Parquet、执行前绑定证据。
- `remote/20261027T204718199147.json`、`remote/20261027T205742995389.json`：实际容器创建与Docker inspect；`vllm-cache-window-post-idle.json/.metrics.txt`：窗口收尾空闲证据。
