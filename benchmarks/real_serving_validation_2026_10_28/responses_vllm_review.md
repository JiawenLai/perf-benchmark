# vLLM Responses ProtocolError：离线审查与唯一探针计划

本页在真实43项矩阵后生成。主代理后来在独立窗口执行了唯一一次原cap32探针，确认event/status矛盾及事实丢失；原正式Run保留。随后在SGLang冷启动期间实施窄修复，源码/native冻结。目标测试、独立审查和全部要求检查通过；最后在恢复的vLLM cacheOFF服务上执行一次同请求正式回归，事实保留通过，严格ProtocolError失败不变。

## 已观察事实

正式 Run `run-160f76008214`，目录 `.scratch/real-serving-2026-10-28/normalization-vllm-v13-ready/openai-responses/`。

- Attempt/Turn failed，error=`ProtocolError`，error_origin=`protocol`，HTTP200。
- 已记录32个non_text输出事件；无usage。finish_reason、incomplete_reason、response_error、response_error_code均为未知。
- 原始请求32输出预算，stream=true、store=false；未增加thinking参数或chat_template_kwargs。
- 正式Attempt/Turn、执行日志均只有稳定ProtocolError分类。当前 `NativeResult` / `DecodeError` 没有保留serde原始错误文本或逐事件详情，无法从现有正式事实恢复具体违规事件。缺字段不是服务报告零值。

## 排序后的可证伪假设

1. **terminal event type与内嵌status矛盾**。固定官方vLLM0.29.0 commit `98dff2a81d747d1dba01a47f939f48c3526d4206` 的 `responses/serving.py:851,865` 在长度截止时设置status=incomplete，而 `1551-1555` 无条件发出 `ResponseCompletedEvent(type="response.completed", response=final_response)`。sequence_number helper、simple streaming外层和background存储路径均原样yield对象，未发现修正type的外层逻辑。我们的 `decoder.rs:204-206` 在吸收terminal字段之前严格检查type与status，相矛盾就ProtocolError，吻合已知缺usage/finish的形态。
2. **terminal JSON字段类型不匹配**。`serde_json::from_slice::<Event>()` 的错误统一映射ProtocolError；例如terminal字段含不被当前typed schema接受的值，也可能在状态写入之前失败。
3. **未支持的事件种类或缺delta**。decoder对于未识别type、要求delta而未提供时明确拒绝。32个已接受的非文本事件不能证明紧随其后的事件是什么。
4. **服务中途错误或无效JSON/SSE内容**。仍可能发生；单纯正常EOF但未terminal通常对应Incomplete而非ProtocolError，故不能把此次简单解释为正常预算终态或普通EOF。

以上保留探针前的排序记录。现在第一项已由下面的单次原请求探针确认；其他项不再用来推断这次探针的原因。固定官方文件与SHA在 `.scratch/real-serving-2026-10-28/vllm-responses-offline/`；实际镜像的三个文件也已由主代理快照核验，均与固定commit相同，不能用本机未版本化 `vllm-main` 代替。

## 严格协议与事实完整性分开判断

OpenAI文档分别定义 `response.completed` 和 `response.incomplete`；后者示例status=incomplete、error=null、reason=max_output_tokens。若实际事件互相矛盾，当前拒绝符合本工具的严格合同，不应为了通过某个vendor放宽或增加兼容fallback。独立上游 [agentic-api#273](https://github.com/vllm-project/agentic-api/issues/273) 已记录不同模型/环境下相同event/status形态，只作独立旁证，不能代替本次探针。[官方streaming事件](https://developers.openai.com/api/reference/resources/responses/streaming-events)

另有独立的事实丢失问题：探针已证实同一请求terminal包含有效的typed server usage/status/reason，而修复前 `feed()` 因type/status早退，没有调用 `response()` 保存这些事实。这是本工具的事实保留缺口，与严格失败判定正确并不矛盾。不能把探针usage补到此前失败Run、不能仅因usage存在改为成功、不能让最终文本快照重复产生输出事件。下述最小修复已通过全套检查及一次独立正式回归。

## 唯一一次探针实际证据

`.scratch/real-serving-2026-10-28/responses-vllm-terminal-probe-once/terminal-diagnostic.json` 记录HTTP200、32个reasoning_text.delta、一个完整终态，正常EOF、无DONE且没有partial SSE。终态为：

```text
event_type = response.completed
sse_event_name = response.completed
response.status = incomplete
incomplete_details.reason = max_output_tokens
error_field_present = false       # 缺席，绝非显式 null
usage.input_tokens = 75
usage.output_tokens = 32
usage.total_tokens = 107
usage.input_tokens_details.cached_tokens = 0
usage.output_tokens_details.reasoning_tokens = 32
```

请求wire/canonical哈希与以下冻结值完全一致。这证明严格ProtocolError正确；而且error缺席不满足v13预算成功要求的explicit-null条件，即使另行纠正eventtype也不能静默记为预算成功。32个reasoning tokens只是本次外部诊断的服务报告，不回填原Run的未知usage，也不增加新的正式reasoning字段。

主代理真实镜像源码快照 `remote/20261027T194239938209.json` 中三个文件均匹配固定官方commit；对照在 `vllm-responses-offline/image-source-comparison.json`：

| 镜像文件（相对vllm包） | SHA-256 |
| --- | --- |
| `entrypoints/openai/responses/serving.py` | `b22caeb63277843bca3547b1334034896f1fc397ba45e3efd188af33f2b64df0` |
| `entrypoints/openai/responses/protocol.py` | `d0d4f4b4776c40ad9744e08ffb9135e1b26af696b7ffb6a5ee3e3a60a1be2c90` |
| `entrypoints/openai/responses/streaming_events.py` | `f2681d82bdb1d041b3d78535db90b556d29c6474f790b783079c7ea156319017` |

## 探针冻结计划与命令（已执行一次，不得重复）

离线使用同一case的Normalization和Executor实际 `build_request()`，请求366 bytes，与正式Attempt profile完全一致。

- wire SHA-256：`fb700fc2131aa80695838910d53dfc68d0b088d8d261954db29d05d5d3ad897b`
- canonical request SHA-256：`9bda8ff0219b658657d4c751e476716b79b36b98339b6d409a229c8404fbe0ab`
- 源档案SHA-256：`3f2860677ab373d0a5e0ae20ee34856e9f0f08641c8faca2222d34ae74fe88cd`
- 目录 `.scratch/real-serving-2026-10-28/responses-vllm-terminal-probe-once/manifest.json` 冻结配置、输入和请求指纹。

主代理在独立窗口执行的命令：

```bash
uv run --no-sync python benchmarks/real_serving_validation_2026_10_28/responses_terminal_probe.py run \
  --prepared .scratch/real-serving-2026-10-28/responses-vllm-terminal-probe-once
```

脚本POST前独占创建one-shot文件，禁止同目录再次运行，无redirect或追加轮次。只保留bounded event type计数、terminal status、incomplete reason、error存在及安全code、usage、hash和探针时钟；不保存输出正文或凭据。这是外部诊断，不能替代正式Run指标或回写原矩阵。

## 已实施的窄修复与验证

**归属仅为 Responses decoder。** 修复前 `decoder.rs:115-137` 的 `response()` 先保存已有字段，再检查output和终态；`feed():204-206` 的矛盾检查跳过了整个保存过程。现将status/reason/error/usage块提为一个私有 `absorb_response_facts(&Response) -> Result<(), DecodeError>` 小函数，正常 `response()` 复用。已知terminal事件发现type/status不符时，先调用该函数，再原样返回 `DecodeError::Protocol`。

这比直接把整个 `response()` 提前更窄：矛盾分支只吸收已经成功反序列化的typed标量，不扫描完整output、不标记done、不更改text/tools、不生成完成frame、输出样本或continuation。未知事件种类或JSON结构错误仍按原逻辑失败，不增加宽松JSON解析、vendor特判、fallback或新 `response_event_type` 字段。

安全约束沿用当前行为：usage只接收明确给出的非负整数，负值不进入usage；missing/null不变成0，明确0仍为观察值；`response_error`保留missing/null/non-null三态，code继续使用既有ASCII/长度限制，不复制error message。保留ProtocolError的origin和non-retryable判定，不能因为usage存在而成功。仅保存服务**报告**的计数，不声称校验了其实际生成正确性。

**无需改现有测量/存储版本。** `docs/architecture.md:239-247,297` 已定义失败保留部分trace/usage和结构化Responses事实；`tests/metrics/test_token_means.py:103-111` 明确断言失败Attempt、Turn的usage保留，同时失败usage不进入成功token总数。Rust Host `http.rs:397-422` 已把 `Content.usage/finish/incomplete_reason/response_error/code` 搬进结果，之后才应用ProtocolError。因此该修复恢复既有v13合同的可观察事实，不改变成功人口、分母、窗口、时间点定义、单位、tuple或schema；`standard-window-v13` / schema22可以保持。若同时放宽type/status矛盾为成功，或新增事件类型领域字段，则另属于合同改动，超出此提案。

目标行为验证已覆盖：

1. 在 `openai_responses/rust/tests/protocol.rs` 增加矛盾terminal参数化用例：原实际形态completed事件/incomplete状态/max_output_tokens/**error缺席**、usage75/32/107/cached0，以及其他矛盾组合；feed仍Protocol，`finish("failed")`保留原status/reason、response_error=None和usage。再覆盖显式null/object三态与安全code；不是把该数据命名为合法成功fixture。
2. 同一Rust用例验证missing/null usage仍为空、明确0保留、负值不被保存；已有malformed JSON、未知type、缺terminal、合法预算成功及ResponseFailed分类必须不变。
3. 前置reasoning/text增量后跟含完整输出快照的矛盾terminal，trace components、样本数、chars和content分类保持仅来源于已接收增量；没有快照双计数或新完成frame。
4. 在 `tests/executor/test_responses_reasoning_smoke.py` 用现有 `_run` fixture 覆盖一个矛盾terminal：native桥接后仍failed / ProtocolError / protocol / retryable=False，同时usage和已有request结构化字段完整、无error message泄漏。复用现有失败usage指标测试确认不进入成功cohort，不另建一套公式或读取通道。

Rust实际形态回归先红（finish空），私有helper后11项协议测试通过；旧native的7个桥接case先红（finish_reason=None），release重建后23项Executor smoke加8项失败usage指标测试全部通过，warnings-as-errors。缺error=None、null=False、object=True、安全code、明确0、缺/null/负usage、32个reasoning样本及ns边界均覆盖。独立Observation agent只读审查通过，无追加修改。

快照 `.scratch/real-serving-2026-10-28/responses-fact-preserve-freeze.json` 保存五个owned源码/测试/文档SHA、全部红绿日志与native SHA `6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72`。measurement仍v13、schema22，没有新增字段或改公式。独立审查代理完成全套检查：pytest 2,961 passed、50 skipped、2 deselected，无warning summary；Executor原coverage.ini综合95.42%；Rust debug/release各72项、fmt/clippy、uvlock均exit0，464个源hash和native不变。完整证据在 `responses-fact-preserve-validation/`。

新独立正式回归目录 `vllm-responses-facts-v13-postfix` 的原366B wire/canonical hash、cap32、无新增thinking、storefalse逐项相同；在主代理恢复vLLM cacheOFF并给窗口后**只运行一次**。新Run `run-c7f206df8beb` 如预期仍failed/ProtocolError、Attempt origin=protocol，Attempt和Turn都保留75/32/107/cached0、HTTP200、incomplete/max_output_tokens、errorMissingNone/codeNone、non_text/32事件和有序raw ns。分别用正式SQLiteResultReader与ArchiveReader读取，Attempt/Turn逐值相同；SQLite及details/attempts、turns、request_facts Parquet的hash均在 `postfix-regression-evidence.json`。

成功cohort仍为空：mean input/output unavailable/no_samples，成功completion cohort的prompt/completion总量0。失败usage保留而不加入成功统计；measurement状态从旧原Run的indeterminate改善为recorded_with_unavailable，非文本TPOT仍不可用。这是事实保留回归通过，**不是normalization transport PASS**。旧43矩阵和唯一外部probe没有覆盖或回填；请求结束即释放窗口，后续审计无追加HTTP。
