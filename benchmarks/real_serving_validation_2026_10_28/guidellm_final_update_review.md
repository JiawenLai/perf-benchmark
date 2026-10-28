# GuideLLM 最后一次请求更新：独立只读审查

2026-10-28。没有发送HTTP、运行测试或修改外部工具。本页针对“原生exit0但只导出15/16请求”的事实完整性，不作性能排名。GuideLLM另有请求参数对齐问题，不能用本页三个运行当作已证明等价的性能对照。

## 原生证据

以下路径相对仓库根，均为已有 `benchmarks.json`，没有回写：

| 运行 | 精确路径 | created / processed / successful / processing | 导出成功行 |
| --- | --- | --- | ---: |
| vLLM GSM8K C1 | `benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-gsm8k-c1-guidellm/benchmarks.json` | 16 / 15 / 15 / 1 | 15 |
| vLLM random C1 | `benchmarks/reports/real-serving-2026-10-28/vllm-seven-tools-v13/r01-random-c1-guidellm/benchmarks.json` | 16 / 16 / 16 / 0 | 16 |
| SGLang GSM8K C1 | `benchmarks/reports/real-serving-2026-10-28/sglang-seven-tools/r01-gsm8k-c1-guidellm/benchmarks.json` | 16 / 16 / 16 / 0 | 16 |

三个文件 SHA-256 依次为：

```text
7798dc6581c2d9c479b226c089aa87c6d2465754f1504c866dcf82529cea4704
65ebe546bd3dc8dab376ff765a05a739be3a528bb1cc119064f6ee28326ccabe
74299670e04dc8b59232650e56791799a7d46d9b92a100a554f5548e8d86a2be
```

失败组明确配置max_requests=16、无warmup/cooldown值。metrics和requests.successful都只有15，不只是展示均值的窗口筛选。其scheduler scalar `end_time=1793128929.419704`、`end_processing_time=None`，但同一导出state的嵌套 `progress.remaining_requests=0`、`stop_time=1793128931.397620`，比scalar结束晚1.977916秒；其余两个对照的processed16、processing0、end_processing_time已填。

## 具体源码候选

源码根 `/Users/zcw/Desktop/workspace/guidellm-main/`。CodeGraph入口本次返回当前perf仓库索引而未建立外部root证据，随后按已知外部文件精确只读；未创建或刷新索引。

1. `src/guidellm/scheduler/worker_group.py:366-410`：`request_updates()`对messaging.get使用 `settings.mp_poll_interval`；源码默认0.1秒，但本轮wrapper/原始command.json明确注入 `GUIDELLM__MP_POLL_INTERVAL=1`，不能把默认值当本轮实际配置。发生TimeoutError且shutdown_event已set就直接break，注释假定“Everything yielded”。
2. 同文件 `received_callback():660-687`：更新计数后，在processed==created及停止条件满足时先set shutdown_event；最终tuple直到693-697才return。
3. `src/guidellm/utils/messaging.py:758-773`：receive_callback先执行，返回后才把最终tuple放入buffer_receive_queue。因此shutdown发布发生在最终tuple可消费之前，存在consumer timeout→看到shutdown→break的交接竞态窗口。pipe路径1154-1167也采用callback先于入队的次序。
4. `src/guidellm/benchmark/benchmarker.py:133-165`：只对scheduler已yield的updates累计，并用最后yield的scheduler_state compile；没有再次读取内部最终state来补齐漏掉的终态。
5. `worker_group.py:715`用默认浅`model_copy()`；`_update_with_constraints():825`原地combine嵌套progress。`constraints/request.py:87-94`根据processed计数决定remaining，只有达到16时才为0并生成stop_time。因此后续内部progress变为0与此前yield的scalar仍停15可以共存，符合原生混合快照。

该路径给出了**具体末次终态交接竞态风险**，且比单纯窗口排除更贴合现有证据。仍缺线程/队列轨迹来证明本次确切交错，不能把候选写成已定案的根因。progress只说明内部达到终态数量的线索，**不能证明第16次是服务端成功、不能补16条或补usage、不能据此认定本工具bug**。原生15/0/0及measurement失败保留。

轮询配置的精确证据为失败case同目录 `command.json`（SHA `6ccf901cde0baa7784212e4a902d8b0babee44889830413c7d487967fd33af6f`）：environment记录 `GUIDELLM__MAX_WORKER_PROCESSES=1`、`GUIDELLM__MP_POLL_INTERVAL=1`。`settings.py:72`声明环境前缀`GUIDELLM__`，95行定义float字段；adapter `guidellm_aiperf.py:200`也明确注入该值。这些均是原轮已有设置，与后来EOS修正无关。竞态讨论不依赖把poll限定成0.1秒。

## 当前源码指纹

| 文件（相对源码根） | SHA-256 |
| --- | --- |
| `src/guidellm/scheduler/worker_group.py` | `375b0f71661cf9c5030bd805a3b1b5751e30a9b0637649d933dd1730cc9f44d4` |
| `src/guidellm/utils/messaging.py` | `e9fbfe750acf43ebea84dec87a11a6c31ba7ca5779228faa733ffd0267cac496` |
| `src/guidellm/benchmark/benchmarker.py` | `52aced867187dccb975d01f31dca2c438ac18a951815f30a69f8f7c977fffcc5` |
| `src/guidellm/scheduler/constraints/request.py` | `20f1d77c213cc6720d8f860ee96c79f7991f39cd6e2cd7c4414431e06e3b07f4` |
| `src/guidellm/scheduler/schemas/state.py` | `3b472ccbe2676554715f624ce4d11535bbbb8e330b052588dfba07f534f12eb9` |
| `src/guidellm/settings.py` | `bd7cc36813207cafc051aa0af947df904ac64dac25466e063a02b51dead7ca10` |

## 服务只读旁证及时间边界

主代理提供的 `remote/20261027T192437974359.json`（相对 `.scratch/real-serving-2026-10-28/`，SHA `e0e39b0c60f4b8e48a179d43b709eb51be5f0ead9e691d518b863eefd8b5f788`）在服务19:21:40–19:22:20范围有16个HTTP200 **stream-start headers**，首个19:21:44.146、最后19:22:14.916；19:22:21.57服务日志running0。

`remote/20261027T192545358871.json`（SHA `1634e7d9adbaaa5b3496d7343f4ecfe81ae6929805b3c65a97ac44db95ab7830`）是单次时钟读取，服务器约快5.53秒，没有正式往返延迟区间。不能把客户端和服务UTC裸值直接相减，也不能把16个HTTP200 headers当作16个完整流式响应成功。以上服务旁证不改变原生15条正式输出与本页未定案限制。
