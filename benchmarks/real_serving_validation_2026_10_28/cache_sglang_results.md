# SGLang 0.5.20 缓存隔离真实结果

服务部署9c0bebd40abe，Qwen3.5-4B，radix开启、cache report开启。Chat与Responses各执行一次固定矩阵，各6 Run、12 Trial、48正式请求，全部成功。每个Run前检查原生running/queue均为0，显式POST /flush_cache返回200；两个Trial之间不重置。并发1，输出预算16。两个协议分别保存正式SQLite/Parquet和完整ResultReader，结果不互相替代。

下表均为正式Attempt的cached_tokens，Turn值逐项一致。每格两个数组分别为Trial1、Trial2，每数组四个请求。问号表示服务未报告，绝不是零。

| 场景 / mode | Chat | Responses |
| --- | --- | --- |
| 跨cycle / none | [?,2048,2048,2048]；[2048,2048,2048,2048] | [0,2048,2048,2048]；[2048,2048,2048,2048] |
| 跨cycle / salt | [?,?,?,?]；[?,?,?,?] | [0,0,0,0]；[0,0,0,0] |
| 跨cycle / first_turn_prefix | [?,?,?,?]；[?,?,?,?] | [0,0,0,0]；[0,0,0,0] |
| 同cycle / none | [?,2048,2048,2048]；[2048,2048,2048,2048] | [0,2048,2048,2048]；[2048,2048,2048,2048] |
| 同cycle / salt | [?,2048,2048,2048]；[?,2048,2048,2048] | [0,2048,2048,2048]；[0,2048,2048,2048] |
| 同cycle / first_turn_prefix | [?,2112,2112,2112]；[?,2112,2112,2112] | [0,2112,2112,2112]；[0,2112,2112,2112] |

Chat观察到明确正命中，但冷请求usage缺失；按预设完整可观测条件，六个case的缓存效果均为indeterminate。未从服务counter、TTFT或缺失值推测零。

Responses冷请求明确报告0，none基线有正命中。salt跨cycle无复用；first_turn_prefix跨cycle减少，本正文恰好为0。同cycle的salt和prefix均允许后续请求复用，第二Trial首请求重新为0，符合既有cycle/Trial隔离合同。此处same-cycle不是每Session各自隔离。prefix不改变system，因此其他正文可能仍命中公共模板/system前缀。

两个协议使用同一固定system和相同long user正文。未加marker时服务实际prompt_tokens=2110；marker请求范围Chat2123–2127、Responses2124–2127。Chat实际completion_tokens=16，Responses实际14，均保留原值；不能称请求实际生成固定16。此为缓存效果与覆盖验证，不作协议性能排名。

Responses离线实际build_request验证store=false、预算16、salt字段仅salt模式存在、首条user marker与system不变。服务镜像源码git94602c9c2b7cbdb8efd5c52802dac6a1c180089e中，Responses模型声明cache_salt，serving_responses的适配/GenerateReqInput路径转交cache_salt。源码路径只是支持线索，实际效果结论以正基线和上表的请求级usage对照为依据。

证据根目录：.scratch/real-serving-2026-10-28/。

- cache-sglang-v13/real-cache-results.json：Chat原结论；usage-summary.json对缺失总量保持unavailable。
- cache-sglang-responses-v13/real-cache-results.json：独立Responses结果；offline-scope-evidence.json只保存身份/正文hash。
- remote/20261027T184420102492.json、20261027T184420270023.json、20261027T184420445126.json：实际镜像源码和git证据。
- sglang-real-e2e-gate-v13/gate.xml：既有真实E2E gate唯一一次通过，1warmup+1正式请求，非缓存效果证明。
