# SGLang / vLLM 监控与缓存综合结论

本轮SGLang 0.5.20与vLLM 0.29.0使用Qwen3.5-4B、RTX4070 Ti SUPER 16GiB。以下均为真实服务；两引擎监控、缓存矩阵和真实E2E均已执行完毕。监控覆盖、缓存效果、协议补验及测试套件分别保存证据，不作为性能排名。

## 两引擎Observation完整链路通过

每引擎恰好一个实际45s诊断配置Run，产品正式Observation discovery→Alloy→Prometheus→monitor API完整运行。

| 引擎 | Run | 三组同时available的实时快照 | 原生服务字段 | exit / discovery |
| --- | --- | --- | --- | --- |
| SGLang0.5.20 | run-2809493ebe78 | 15 | sglang:num_running_reqs、sglang:num_queue_reqs | 0 / 已清理 |
| vLLM0.29.0 | run-c640b25b6c5d | 15 | vllm:num_requests_running、vllm:num_requests_waiting | 0 / 已清理 |

两者都实际取得DCGM_FI_DEV_GPU_UTIL、DCGM_FI_DEV_FB_USED、DCGM_FI_DEV_POWER_USAGE。这里的“同时available”指同一次产品monitor视图中的三组状态，不表示客户端、服务、GPU严格同一物理时钟同步采样；各自抓取时点与freshness仍按实际source timestamps保留。

SGLang证据：.scratch/real-serving-2026-10-28/observation-sglang-http-read-fix/；vLLM证据：.scratch/real-serving-2026-10-28/observation-vllm/。两目录均有report.json、monitor-*.json、final-coverage.json、final-monitor.json及正式SQLite/Parquet。它们验证产品观察链路，未测Observation开销、未验零开销或常态性能。

vLLM结束后另存post-run-idle.metrics.txt/json，真实HTTP200、原生num_requests_running=0、num_requests_waiting=0；确认空闲后释放窗口，没有执行cache/reset/restart。该只读空闲快照是收尾证据，不替代正式Observation。

前一次observation-sglang预检在发送负载前失败，load_sent=false，无正式Run。原因是本次新helper把aiohttp单次content.read(n)当成完整响应；修为完整read后再检查大小。该问题未出现在已检查的生产异步读取路径，不能记为产品缺陷。

真实SGLang前后对照确认一个产品配置缺陷：Alloy默认名称协商把服务冒号指标转为下划线，出现up=1但产品原生query无结果。两个正式deploy/observation配置显式使用utf8验证与allow-utf-8保留名称后，原生query恢复。后续vLLM完整Run也实际读到上述原生冒号字段；因此两引擎最终链路通过，但vLLM没有另外重做修复前的失败对照。没有指标别名或fallback；两份真实配置均通过Alloy validate。前后证据保留于observation-before-name-negotiation与observation-after-name-negotiation。

Windows WDDM/WSL2上实际DCGM exporter 4.6.1-4.8.4-distroless的上述基础字段可用；DCP profiling不支持，未伪造或宣称已覆盖profiling。GPU原始指标、字段availability和Mac/Alloy抓取证据在observation-preflight及后续前后对照目录。

## Chat与Responses缓存结论分开

cache-on部署9c0bebd40abe明确启用radix和cache report。两个协议各独立6Run/12Trial/48正式请求，全成功；每Run前原生running/queue均为0并显式reset成功，Trial之间不reset。完整表格与实际usage见cache_sglang_results.md。

| 协议 | 已观察事实 | 缓存结论 |
| --- | --- | --- |
| Chat | none正命中2048；同cycle salt后续2048、prefix2112；冷请求不报告cached_tokens | 六case均indeterminate，缺失不补零，服务counter不代替usage |
| Responses | none有明确0及2048正命中；跨cycle salt/prefix全明确0；同cycle后续2048/2112，第二Trial首请求重新0 | 观察到salt隔离、prefix减少、同cycle共享及跨Trial边界 |

Responses使用同一system/long user，store=false由现有Executor注入并经实际build_request离线核对。服务镜像源码声明并沿适配路径转交cache_salt；源码只支持路径解释，效果以请求级正基线和对照为依据。两协议的结果不能互相替代。

实际非marker输入为2110tokens，marker输入Chat2123–2127、Responses2124–2127。预算均16，但Chat实际输出16、Responses14，均保留usage原值。此Responses缓存矩阵thinking=false、输出为text；不要与下面原输入的non_text协议补验混同。

证据：cache-sglang-v13与cache-sglang-responses-v13下的real-cache-results.json、正式ResultReader/SQLite/Parquet、offline-scope-evidence.json、原生metrics/reset响应，以及usage-summary.json。缺失总量保持unavailable；已知子集和另列，不伪称完整总量。

vLLM在实际cache-on容器b5416a515191启用prefix caching与prompt token details，独立Chat/Responses各6Run、12Trial、48请求。Chat48成功且cached usage全部可观测：none首Trial为[0,1584,1584,1584]、第二Trial全1584；跨cycle salt/prefix全0；同cycle salt每Trial为[0,1584,1584,1584]、prefix为[0,2112,2112,2112]。这支持本正文的跨scope隔离/减少及同scope允许复用。

vLLM Responses48请求均严格failed/ProtocolError，预算终态event/status矛盾未被兼容处理；有效usage和标量仍保留，cached数组独立观测为同样模式，但六case缓存结论仍indeterminate，不能称Responses通过。该矩阵thinking=false、输出text，与原cap32 reasoning诊断不同。

vLLM Chat原provenance有执行流程错误：绑定断言失败后未阻止依赖执行，原deployment_id仍为PENDING；这属于验证流程问题。原正式结果未改写，独立deployment-attestation.json以真实Docker部署/端口映射、独占窗口及158个原产物SHA作事后佐证。Responses与gate执行前绑定正确。完整逐case表格、RunID及此来源限制见cache_vllm_results.md。

## 修复与独立协议/E2E补验

真实失败事实审计发现全部失败cohort的mean_input/output_tokens错误发布available0；原响应usage仍保留。v13修为无成功分母时None/unavailable/no_samples，真正报告零的成功usage仍available0，空成功总和保持零。

另确认合法Responses预算终态被混为缺终态错误。v13保留原生status及三个标量，仅max_output_tokens且error明确null作为成功；真正服务失败、其他原因、EOF和协议矛盾保持严格。唯一正式补验run-ad11394042b4：HTTP200、incomplete/max_output_tokens/errorFalse、usage75/30/105 cached0、Attempt/Turn成功；non_text TPOT仍unavailable。旧v12两轮失败及56组比较未回写，四份原正式JSON exports SHA未变。

既有SGLang真实E2E gate唯一一次通过，health200后1warmup+1正式请求，1 passed/4.62s。gate检查准备与可靠结果合同，不能替代缓存效果证据。

既有vLLM真实E2E gate也仅一次，1warmup+1正式请求，1 passed/4.87s。缓存窗口结束另存vllm-cache-window-post-idle.json/.metrics.txt，原生running/waiting均0后立即释放；最终正常部署由主任务管理。

后续vLLM真实event/status矛盾还暴露了失败请求usage在解析前丢失的问题。增加局部事实收集后仍保持ProtocolError，不增加schema、fields或兼容路径。当前native SHA6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72。独立真实回归run-c7f206df8beb保留失败状态及usage75/32/107、cached0、原生incomplete/max_output_tokens、error缺席None、non_text32输出事件及原始时钟；SQLiteReader与ArchiveReader一致。回归通过不改变原normalization失败结论。

最初预算终态/空均值修复验证为2954passed、覆盖95.42%、Cargo debug/release各70；后续失败事实修复的最终冻结验证为2961passed/50skipped/2deselected，无warning，原执行链覆盖配置综合95.42%，Cargo debug/release各72、fmt/clippy、uvlock通过。464生产/测试/build源码及native前后hash稳定，artifact保持22、measurement v13。后续benchmark计数解析测试由主任务独立追加验证，不把本轮旧计数称为全任务最终测试总数。

修复汇总源：.scratch/real-serving-2026-10-28/product-fix-validation.json；后续完整冻结验证为responses-fact-preserve-validation/validation.json。两引擎监控、缓存与gate窗口均已完成释放；保留原失败、不可观测值和来源限制。
