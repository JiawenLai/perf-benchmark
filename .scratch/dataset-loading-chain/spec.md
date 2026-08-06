# Dataset Resource Loading, Normalization, and Bounded Supply

Status: complete
Triage: complete

## Problem Statement

性能测试用户需要把本地文件、已下载的数据集目录或公开 Hub Dataset ID 交给工具，由工具
在 Trial 前确定性地获取、加载、规范化、排序、选择和冻结为 Prepared Dataset。当前实现把这些
语义分散在 Reader、Hub descriptor、Record Adapter、Builder、SQLite staging 和 Selection 中，并把来源类型、
物理格式和插件选择暴露给用户。

这导致了几个直接问题：

- Hub Dataset 被串行改写为 JSONL，然后再次逐行读取，丢失原生分片、Parquet/Arrow 和 SDK 批处理能力。
- JSONL、JSON、CSV 和 XLSX 逐行构造 Python object；Parquet/Arrow 也逐 scalar `as_py()`，列式批处理优势被抹掉。
- 目录不递归，逐文件串行读取，并用“文件名最长数字段”猜测时间顺序。
- 当前 Selection 先执行 Selector 再执行 Orderer，使 first N、随机和历史选择在并发加载后容易依赖不确定的物理顺序。
- Tokenizer 和 Dataset 各自暴露 Hub priority、revision、auto/local 分支，且 tokenizer 在不需要精确 token 的路径也可被过早要求。
- 多模态数据可能被 Reader 解码，但没有 Media Reference、Prepared Media Store、Protocol capability 和请求编码的完整端到端合同。
- 数据平面依赖 Python 单行对象和两份 SQLite 写入，大数据的物理存储和有界流式供给不能充分交给成熟数据引擎。

真实 SWE-bench 验收数据包含 9,600 个 JSON object 文件，总计约 1.91 GiB，且
`messages[].content` 在同一记录内同时包含字符串和数组。当前串行内容 hash 约需 3.97 秒，
当前 Directory Reader 在热缓存下 10 秒仅读取 5,752 个文件，而 PyArrow JSON scanner 和
HuggingFace JSON loader 均无法保真加载该异构嵌套字段。因此用户需要的不是一个“线程数开关”，而是一条
有界、可追溯、可保真、能利用多文件并发的 deep Dataset Loading Chain。

## Solution

用一个 Resource Locator 语义统一 Dataset 和 Tokenizer 的本地路径与 Hub ID。显式本地路径或已存在的
相对路径从本地加载；否则 `namespace/name` 作为 Hub identity，固定按 HuggingFace 后 ModelScope 尝试。
不提供 provider、priority、resource mode 或 local-only 配置。Hub 默认 revision 可以更新，但每次准备必须
解析为不可变 commit 并写入 Run Provenance。

Dataset Artifact 保留 SDK 下载或本地已有的原生物理格式，不改写为 JSONL。Dataset Loading Chain
先尝试已安装的 HuggingFace 和 ModelScope 官方 SDK，再用 PyArrow 与 DuckDB 加载标准数据文件。
明确的 SDK 托管布局必须由所属 SDK 加载；标准文件在 SDK 不适用时交给通用引擎。所有加载路径只允许
Arrow RecordBatch、streaming IterableDataset 转 Arrow batch，或 `keep_in_memory=False` 的 mmap/batch 输出。

本地格式根据文件后缀自动推断，可用单一 format override 处理本地歧义。目录递归发现数据文件；
只有一种格式时自动选择，多格式时必须显式指定并仅选中匹配文件。单文件是完整 Dataset Selection Scope。
Hub subset/split 只有唯一值时自动选择，多值时要求显式指定。

多文件 Dataset Selection Scope 使用内部自适应、有界的 Dataset Loading Concurrency。并发度由 CPU、文件数、
batch 大小、内存预算和文件句柄上限共同推导，不增加用户 worker/thread 配置。单个普通 JSON 文件
保持单流，但单个列式文件可由引擎在 row group/fragment 内部并发。Loader 按 batch 完成顺序写入，
不等待、不重排；每条记录保留稳定源键。

本地内容 hash 使用同一套有界多文件并发，每文件计算 SHA-256 后按相对路径确定性聚合。
cache miss 接受 hash 与加载两遍 I/O。准备前后重新验证选中文件清单、大小和 modification time；
准备期间新增、删除或修改任一选中文件均丢弃临时结果并明确失败。modification time 只用于并发修改检测，
不是内容身份。

一个 Selection Scope 内的文件按字段名联合 schema：缺失字段补 null，同名字段只接受无损共同类型提升，
无兼容类型时终止准备。对 JSON 嵌套联合类型，Loading Chain 允许以 Arrow-compatible JSON value 保真载体
交给 Record Normalizer，不强制把多模态 content 字符串化。

删除自有 RawRecord 数据平面和空 Adapter 层。Loader 输出 Arrow RecordBatch，Record Normalizer 作为 batch-in/batch-out
能力生成唯一 canonical Arrow workload schema，配置名称收敛为 `dataset.normalizer.kind`。非预期的 Loader、schema 或
Normalizer 错误终止准备，不提供 skip-bad-row 开关。Prepared Dataset 是逻辑冻结合同；Arrow、Parquet、DuckDB 或
SQLite 的物理组合不是用户插槽。

Orderer 在 Selector 之前为全部 Prepared Dataset 单元建立 Selection Order。默认源键为相对路径与文件内行位置；
Dataset Compatibility Profile 可以显式声明文件名时间提取和格式，改用 timestamp、relative path、row position。
Selector 只过滤、配额或截断已排序流，不改变幸存 rank。历史最早、稳定随机等旧排序型 Selector 收敛为
Orderer 与普通 Selector 的组合。这是逻辑语义，DuckDB 可以在结果等价时下推过滤、使用 Top-N 或窗口计划，
不强制物化一份全量排序中间表。

多模态 canonical input 使用有序 Content Part：Text 或 Media Reference。远程媒体在准备时本地化，与 Prepared Dataset
共享发布、lease 和清理生命周期。Protocol 声明支持的媒体种类、位置、数量、混合组合和上限；prepare 使用
Dataset 安全上限与 Protocol 上限的较小值验证。不隐式转码，不兼容媒体在 prepare 失败，Protocol 是唯一线上编码所有者。

Tokenizer 使用与 Dataset 同样的 Resource Locator 和固定 Hub 链。只在冻结后的插件能力推导出 Tokenizer Requirement
时解析。显式 tokenizer path 优先；未配置时由 target model 推断 Hub ID，按 HuggingFace、ModelScope 尝试；
离线或 Hub 失败后只允许 verified Bundled match，不允许名称相似匹配。完全不需要 tokenizer 的组合不解析、不下载、
不验证 tokenizer。

Source Token Stream 把加载列中的标量文本值按 Dataset Source Order 投影、tokenize 并丢弃行边界；
问题、答案和 metadata 值一视同仁，字段名、序列化符号、null、binary 和媒体内容排除。Token Corpus Generation
按顺序获取连续 token 窗口，不足时确定性循环，无可用文本 token 时失败。Empirical Dataset Generation 作为
独立插件从源数据学习长度、会话形状和 turn growth 分布，不与显式 synthetic distribution 混为一个模式。

数据准备、文本/媒体物化和动态 turn 生产不在目标网络 event loop 执行。运行供给使用有界、按数量和字节双限制的
prefetch，内部生产者必须在消费者前保持充足水位。每个 Run 在 measured Trial 前强制执行不超过 10 秒的 Data Supply
Envelope 校准，最多约 2 秒初始化、8 秒测量，生产能力必须至少为预期或 warmup 观测消费的 2 倍。不达标时不开始
measured Trial；Trial 中发生 Input Starvation 时该 Trial 立即无效，保留部分事实仅供诊断。

目标运行环境为 Linux、8 vCPU、16 GiB、NVMe 连续读取至少 1 GiB/s；cgroup `memory.max=512 MiB`，
steady `memory.current<=460 MiB`。数据规模目标是 10^8 rows / 1 TiB，通过内存、batch、prefetch、外部排序和物理
存储不变量与小型阶梯测试证明，不实际构造 1 TiB 数据。正式供给资格验证必须在 10 秒内完成，
覆盖确认的四档供给 profile 并在测量区间内零 starvation，不得通过扩大内存达标。

## User Stories

1. As a benchmark operator, I want one Resource Locator for datasets, so that local paths and Hub IDs do not require different configuration modes.
2. As a benchmark operator, I want an existing relative path to win over a same-shaped Hub ID, so that local data is never bypassed unexpectedly.
3. As a benchmark operator, I want a missing explicit absolute or relative path to fail locally, so that a typo is not sent to a Hub.
4. As a benchmark operator, I want an unresolved namespace/name to try HuggingFace then ModelScope, so that provider behavior is fixed and predictable.
5. As an offline operator, I want local resources to work with no installed or reachable Hub provider, so that offline execution needs no mode switch.
6. As an operator, I want a failed Dataset Hub chain to explain how to download and configure a local path, so that recovery is actionable.
7. As a reproducibility analyst, I want every remote preparation to record an immutable resolved commit, so that a later Run can identify exact source content.
8. As a benchmark operator, I want a provider's updated default revision on a later preparation, so that an unpinned locator follows the current dataset rather than stale cache.
9. As a benchmark operator, I want downloaded artifacts to retain their native layout and format, so that Parquet, Arrow, media, and SDK metadata are not flattened into JSONL.
10. As a local dataset user, I want file format inferred from the suffix, so that ordinary inputs need only a path.
11. As a local dataset user, I want a format override only when a local directory is ambiguous, so that configuration remains minimal.
12. As a directory user, I want supported files discovered recursively, so that downloaded snapshot subdirectories are usable.
13. As a directory user, I want one detected format selected automatically, so that homogeneous shard directories require no declaration.
14. As a directory user, I want multiple detected formats to fail unless one is selected explicitly, so that unrelated files are not silently merged.
15. As a single-file user, I want that file treated as my complete Selection Scope, so that absent sibling shards are not guessed as missing.
16. As a Hub dataset user, I want unique subset and split values inferred, so that unambiguous datasets remain concise.
17. As a Hub dataset user, I want multiple subset or split values to require explicit selection, so that the tool never silently defaults to train.
18. As an operator with an SDK-managed local dataset, I want its official SDK to load it, so that save-to-disk and snapshot metadata are honored.
19. As an operator with ordinary local files, I want installed official SDKs tried before generic scanning, so that supported native behavior is reused.
20. As an operator, I want an inapplicable SDK to delegate and a recognized broken managed layout to fail, so that corruption is not hidden by another parser.
21. As a performance engineer, I want every loader to produce bounded Arrow batches or memory-mapped batches, so that total dataset size does not determine RSS.
22. As a performance engineer, I want a multi-file directory read concurrently, so that thousands of small JSON files do not serialize startup.
23. As a performance engineer, I want concurrency derived internally, so that users do not tune worker counts per machine.
24. As a performance engineer, I want queues bounded by rows and bytes, so that faster workers cannot exhaust the 512 MiB budget.
25. As a diagnostic user, I want effective loader concurrency recorded, so that supply failures can be explained.
26. As a single JSON file user, I want one sequential stream, so that unnecessary file-level scheduling adds no overhead.
27. As a Parquet or Arrow user, I want row groups and fragments scanned with engine-native parallelism, so that columnar formats retain their performance advantage.
28. As a reproducibility analyst, I want multi-file content hashes aggregated deterministically, so that worker completion order cannot change Prepared Dataset identity.
29. As an operator, I want a dataset modified during preparation to fail atomically, so that identity never describes different loaded bytes.
30. As a schema owner, I want missing fields represented as null and lossless compatible types unified, so that optional fields work across shards.
31. As a schema owner, I want incompatible same-name field types to fail, so that data is not silently stringified.
32. As a multimodal user, I want JSON string-or-array message content preserved, so that heterogeneous OpenAI-style messages remain valid.
33. As a maintainer, I want Loader-to-Normalizer data to remain Arrow batches, so that no private row object model duplicates framework behavior.
34. As a maintainer, I want dataset.normalizer to name semantic compatibility mapping, so that physical loading and record meaning are not conflated.
35. As a dataset author, I want an unexpected bad row to terminate preparation, so that benchmark populations are not silently changed.
36. As a benchmark operator, I want one canonical input schema per Prepared Dataset, so that every selected unit has one request meaning.
37. As a selection user, I want Orderer applied before Selectors, so that first N and quotas operate on declared rank.
38. As a selection user, I want default rank based on relative path and in-file position, so that parallel ingestion stays reproducible.
39. As a historical dataset user, I want a Compatibility Profile to parse filename timestamps explicitly, so that time order is never guessed from arbitrary digits.
40. As a selection user, I want random and historical ranking expressed by Orderers, so that Selectors never hide another ordering.
41. As a performance engineer, I want equivalent ordering and selection fused by the query engine, so that first N can use Top-N rather than a full materialized sort.
42. As an image dataset user, I want images preserved through loading, preparation, and target request encoding, so that load-only support is not called multimodal support.
43. As an audio dataset user, I want audio preserved through the same lifecycle, so that audio references do not become dangling local paths.
44. As a video dataset user, I want video preserved through the same lifecycle, so that protocol capability decides whether it can be sent.
45. As an operator, I want remote media localized during preparation, so that Trial execution has no hidden media network dependency.
46. As an operator, I want media owned by the Prepared Dataset lifecycle, so that release cannot leave inconsistent data and media state.
47. As a protocol maintainer, I want Protocol media capability declared, so that unsupported kinds, placements, counts, or mixtures fail before target I/O.
48. As a security reviewer, I want per-item and decoded media limits to use the stricter Dataset and Protocol bound, so that decompression and payload attacks are bounded.
49. As a user, I want incompatible media to fail rather than be transcoded, so that benchmark input remains traceable to source.
50. As an operator, I want tokenizer resolution skipped when no selected capability needs exact tokenization, so that unrelated workloads do not fail offline.
51. As an operator, I want an explicit tokenizer locator to win, so that private and self-deployed models can use their real local tokenizer.
52. As an operator, I want an absent tokenizer locator inferred from target.model, so that official model IDs need no duplicate configuration.
53. As an offline operator, I want only a verified Bundled tokenizer fallback, so that a similar tokenizer is never substituted silently.
54. As a self-deployed model user, I want a clear explicit-path error when no Hub or Bundled match exists, so that a private model ID remains supported.
55. As a synthetic workload user, I want generation without a source dataset when the selected generator supports it, so that Dataset is not globally mandatory.
56. As a corpus generation user, I want all scalar source text values tokenized in source order, so that questions, answers, and metadata can contribute without custom field mapping.
57. As a corpus generation user, I want contiguous token windows and deterministic cycling, so that fixed-length prompts are reproducible.
58. As an empirical generation user, I want a separate distribution-learning plugin, so that empirical and explicit synthetic semantics do not blur.
59. As a benchmark operator, I want all source and media I/O outside the target event loop, so that measured latency excludes client disk stalls.
60. As a performance engineer, I want a mandatory pre-Trial supply calibration, so that an underpowered producer cannot make a target appear slow.
61. As a performance engineer, I want producer capacity at least twice expected consumption, so that normal jitter does not cause starvation.
62. As a performance engineer, I want Input Starvation to invalidate the Trial immediately, so that partial target metrics are never qualified.
63. As an auditor, I want partial starvation facts retained only as diagnostics, so that failure remains explainable without contaminating conclusions.
64. As an operator, I want data-plane memory bounded below a 512 MiB cgroup limit, so that large datasets do not OOM the benchmark client.
65. As a scale tester, I want bounded invariants proven for 10^8 rows / 1 TiB with small staircase tests, so that CI does not need a 1 TiB fixture.
66. As a release engineer, I want the 9,600-file SWE-bench dataset used as an external performance gate, so that heterogeneous real-world JSON behavior is verified.
67. As a test maintainer, I want a small anonymized fixture with the same heterogeneous message shapes, so that functional regressions run in ordinary CI.
68. As a maintainer, I want mature SDK and data-engine mechanisms reused, so that the project does not invent a private big-data framework.
69. As a maintainer, I want physical Prepared Dataset storage hidden, so that Arrow, Parquet, DuckDB, or SQLite can evolve without user configuration.
70. As an operator, I want all acquisition, loading, normalization, ordering, selection, tokenizer, media, and supply facts in provenance and diagnostics, so that a Run can be audited.

## Implementation Decisions

- Replace the accepted resource-policy ADR because its configurable Hub Priority Policy, required revision, JSONL materialization, and bundled-first tokenizer rules conflict with this specification.
- Keep Resource Locator, Resource Acquisition Policy, Dataset Loading Chain, Record Normalizer, Prepared Dataset, Orderer, Selector, Content Part, Media Reference, Tokenizer Requirement, Input Starvation, and Data Supply Envelope meanings aligned with the domain glossary.
- Use one application-owned Prepared Dataset lifecycle interface as the primary preparation seam. Acquisition connectors, physical loaders, hash workers, Arrow/DuckDB details, media publication, and physical stores remain internal.
- Keep Selection as a separate high-level seam because Orderer and Selector capabilities vary independently from acquisition and normalization. Change its logical plan from Selector-then-Orderer to Orderer-then-Selector.
- Keep LoadEngine as the runtime supply and starvation seam; do not create another scheduler or workload-mode-specific producer loop.
- Keep Protocol encoder interfaces as the final media-capability and wire-encoding seam; dataset modules never own provider-specific JSON or multipart encoding.
- Interpret Dataset and Tokenizer locators as explicit local paths, existing relative paths, then unresolved namespace/name identities in that order.
- Fix automatic provider order to HuggingFace then ModelScope. Provider installation, availability, and misses are internal attempt facts, not configuration.
- Remove Hub provider, priority, resource-mode, local-only, and required-revision user configuration. Resolve provider defaults to immutable revisions on each preparation and record both requested/default intent and resolved commit.
- Preserve provider-native downloads and local snapshots. Runtime Artifact Cache remains SDK-managed preparation input; a published Prepared Dataset does not depend on disposable Hub cache state during a Trial.
- Represent format as physical encoding, inferred from local suffix and optionally overridden only for local ambiguity. A directory is layout, not format.
- Recognize official managed layouts through their owning SDK. SDK absence or corruption is terminal for a recognized managed layout; only inapplicable loaders delegate.
- Make HuggingFace and ModelScope optional connectors. Make PyArrow and DuckDB the fixed generic data plane and query engine dependencies.
- Accept only batch-bounded, byte-bounded, streaming, or memory-mapped outputs. Reject SDK paths that can only materialize the complete dataset in process memory.
- Recursively discover unmanaged local files. Select one inferred format automatically, require an override for multiple formats, and never merge formats implicitly.
- Treat one explicit file as a complete Dataset Selection Scope. Do not infer or require absent siblings.
- Infer subset and split only when exactly one value exists. Multiple values fail with available choices and require an explicit value.
- Use internally derived bounded concurrency only for independently readable files or engine-native fragments. Do not expose a worker-count setting.
- Bound task submission, open files, RecordBatches, reorder metadata, and downstream queues by both count and bytes under the Dataset memory budget.
- Hash selected local files with the same bounded multi-file concurrency. Deterministically aggregate per-file identities by relative path.
- Preserve the accepted two-pass cache-miss behavior: content identity before cache lookup, then data loading. Do not add a third full-content pass.
- Detect Selection Scope mutation with a before/after selected-file manifest. Modification metadata detects races but never substitutes for content identity.
- Assign every record a stable source key independent of materialization order. Loader output and physical storage order are explicitly non-semantic.
- Union per-file schema by name, fill missing fields with null, and allow only lossless common-type promotion. Preserve heterogeneous JSON values in an Arrow-compatible representation when no ordinary scalar/struct union can represent them losslessly.
- Replace row-at-a-time RawRecord and Record Adapter data flow with Arrow RecordBatch input and output. Rename the user-facing and plugin capability to Record Normalizer and remove the old Adapter shell without compatibility aliases.
- Require one canonical Arrow workload schema per Prepared Dataset. Record Normalizers own public dataset compatibility and intentional filtering; unexpected parse, schema, and normalization failures are terminal.
- Keep Prepared Dataset as a logical immutable contract. Select Arrow, Parquet, DuckDB, SQLite, or combinations as internal physical storage based on boundedness and query needs rather than a user slot.
- Apply Orderer logically before every Selector. Orderers alone derive rank; Selectors only filter, apply quotas, or truncate while preserving surviving rank.
- Replace historical-earliest and random Selector behavior with historical or stable-random Orderers composed with first/limit selection. Per-group quota operates on the already ranked stream.
- Let the query engine fuse logically equivalent Orderer and Selector operations, including predicate pushdown, Top-N, and partitioned quota windows. Use disk-backed external sorting only when no equivalent bounded plan avoids it.
- Model canonical multimodal input as ordered Text or Media Reference Content Parts. Do not claim a media kind is supported until loading, normalization, preparation, Protocol validation, media access, and actual request encoding all work.
- Localize remote media at preparation and publish it in a Prepared Media Store with the same atomic lifecycle as its Prepared Dataset. Store references and identities in facts, not base64 or binary bodies.
- Do not transcode media implicitly. Validate type, per-item size, aggregate size, cardinality, placement, mixed combinations, and decoded structure before target I/O.
- Derive Tokenizer Requirement from the frozen composition. Do not add a tokenizer-required user switch.
- Resolve a required tokenizer from an explicit locator, otherwise target.model through HuggingFace then ModelScope, otherwise a verified Bundled match. Failure guidance requires an explicit local locator. Never use unverified similarity.
- Permit dataset-free generation when the generator capability supports it. Keep Token Corpus Generation and Empirical Dataset Generation as separate capabilities from explicit synthetic distributions.
- Form Source Token Stream from scalar text values only, preserving Dataset Source Order and discarding row boundaries. Exclude field names, serialization syntax, null, binary, and media bytes.
- Keep target event loops free of dataset, tokenizer, media, and dynamic-turn file I/O. Use bounded background production and prefetch behind the existing WorkloadFeed interface.
- Add mandatory per-Run Data Supply Envelope calibration before measured target traffic. Initialization plus measurement remains at most 10 seconds and requires at least 2x row and byte headroom.
- Treat runtime Input Starvation as immediate Trial invalidation with diagnostic facts retained and qualification metrics excluded.
- Enforce a hard 512 MiB cgroup target and steady memory.current at or below 460 MiB. Memory may scale only with configured batches, bytes, queues, fragments, active sessions, and in-flight work, never total rows or bytes.
- Retain physical and semantic provenance: locator, provider attempts, resolved revision, native artifact identity, format/layout, scope hash, loader and SDK versions, effective concurrency, schema, Normalizer, media facts, tokenizer evidence, Orderer, Selectors, physical supply plan, and calibration result.
- Do not add a private distributed-data abstraction. Prefer official SDK, PyArrow, DuckDB, Arrow RecordBatch, memory mapping, query-planner, and external-sort capabilities.

## Testing Decisions

- Treat the Prepared Dataset lifecycle interface as the primary test surface. Tests supply local files, managed-layout adapters, and fake Hub connectors and assert Prepared Dataset facts, canonical batches, errors, and lifecycle outcomes rather than private loader classes.
- Treat Selection application as the ordering test surface. Assert final selected IDs/ranks and manifest facts; do not assert temporary SQL tables or physical insertion order.
- Treat LoadEngine trial execution as the supply test surface. Assert calibration gating, no target I/O before qualification, bounded prefetch, Input Starvation invalidation, and retained diagnostics.
- Treat Protocol encoders as the media test surface. Assert actual JSON/multipart bodies refer to the intended image, audio, or video bytes; a loader-only test is insufficient.
- Reuse existing Prepared Dataset lifecycle, directory reader, streaming reader, HuggingFace acquisition, tokenizer repository, selector-chain, prepared-feed, memory, synthetic generation, multimodal protocol, and trial-phase tests as prior art, replacing tests that cross retired private seams.
- Add Resource Locator table tests for existing relative paths, explicit missing paths, Hub IDs, private/self-deployed model IDs, no-provider offline use, provider misses, and actionable local-path errors.
- Add connector contract tests for fixed HuggingFace-to-ModelScope order, optional missing packages, immutable resolved revisions, moving defaults, cache reuse, and native artifact preservation.
- Add managed-layout tests for HuggingFace save-to-disk, Hub snapshots, ModelScope-managed layouts, and ordinary standard files. Recognized corrupt or unsupported managed layouts must not fall through silently.
- Add format tests for JSON object, JSON array, JSONL, CSV, XLSX, Parquet, Arrow IPC, recursive homogeneous directories, ambiguous mixed-format directories, and explicit single files.
- Add subset/split tests for unique inference, multiple-choice failure, and explicit selection.
- Add bounded multi-file tests that force out-of-order worker completion and assert source keys, content identity, and selected results remain stable.
- Add source-mutation tests for file modification, addition, and deletion during hash/load; assert temporary publication is removed and no cache hit is created.
- Add schema tests for missing optional fields, nullability, numeric widening, nested compatible structures, string-or-array JSON content, and incompatible conflicts.
- Add batch Normalizer contract tests through the Prepared Dataset seam for request, conversation, public compatibility profiles, intentional filters, and terminal bad rows.
- Add configuration tests proving dataset.normalizer.kind is canonical and retired reader/adapter/hub-priority/resource-mode/local-only forms are rejected rather than aliased.
- Add Orderer-before-Selector tests for preserve/first, historical/first, stable-random/first, composite order, token filters, per-group quota, equal timestamps, and parallel ingestion. Assert Selector plugins cannot change ranks.
- Add plan-level tests showing logically equivalent Top-N, filter pushdown, and quota results without requiring a particular query-plan string.
- Add end-to-end Content Part tests for local and remote image, audio, and video; ordered mixed content; media lifecycle; protocol limits; aggregate Dataset limits; unsupported combinations; missing files; and no implicit transcoding.
- Add Tokenizer Requirement tests proving unused tokenizers are untouched, explicit paths win, target.model infers Hub identity, provider fallback order is fixed, verified Bundled fallback is offline-only, and unmatched private models require an explicit path.
- Add Source Token Stream tests proving all scalar values contribute in source order, row boundaries disappear, binary/media/null and field names do not contribute, fixed windows are contiguous, exhaustion cycles deterministically, and empty text fails.
- Add Empirical Generation contract tests separate from explicit synthetic distribution tests.
- Add a small anonymized fixture whose messages contain both string and array content and whose filenames encode equal and different timestamps. It must run in normal CI without external data.
- Add a real-data benchmark using the external 9,600-file, approximately 1.91 GiB SWE-bench directory. On the reference environment, a cache miss must complete recursive discovery, two-pass hash/load, schema handling, normalization, Orderer, and Selector in at most 10 seconds with memory.current at or below 460 MiB and deterministic output across repetitions.
- Add small staircase performance tests for the confirmed supply profiles: 4 KiB text at at least 40k rows/s and 160 MiB/s; 128 KiB text at at least 4k rows/s and 500 MiB/s; 2 MiB multimodal at at least 200 rows/s and 400 MiB/s; 16 KiB dynamic turns at at least 10k turns/s and 160 MiB/s.
- Require every Run calibration to finish within 10 seconds and retain observed rows/s, bytes/s, headroom ratio, effective concurrency, memory high-water, and pass/fail reason.
- Keep the complete four-profile zero-starvation supply qualification below ten seconds so it can run in the ordinary acceptance suite. Do not use a 1 TiB fixture; prove scale through bounded-memory invariants and increasing small inputs.
- Run dependency lock checks, Ruff, compileall, focused tests after every tracer slice, all non-E2E tests at completion, code-size gates, import-boundary gates, diff checks, and the external dataset benchmark on the reference machine.
- Review tests against the chosen interfaces after migration and delete private Reader/Adapter/temporary-table tests that no longer describe supported behavior.

## Out of Scope

- A user-selectable Hub provider, provider priority, resource mode, local-only mode, region detection, mirror guessing, or loader worker count.
- Treating HuggingFace or ModelScope as a Dataset Format.
- Re-encoding downloaded native artifacts to JSONL or another canonical source format.
- Automatically merging different local Dataset Formats in one directory.
- Guessing a split named train when multiple splits exist.
- Guessing filename timestamps without a Dataset Compatibility Profile.
- Using worker completion order, filesystem enumeration order, path modification time, or a similar tokenizer as semantic identity.
- Silently skipping malformed records, schema conflicts, missing media, or normalization errors.
- Implicit image, audio, or video transcoding.
- Claiming multimodal support when data cannot reach a compatible target request.
- Exposing Arrow, Parquet, DuckDB, SQLite, database path, or Prepared Media Store layout as a user storage slot.
- Building a custom DataFrame, distributed scheduler, object-store protocol, or private big-data framework.
- Verifying scale by constructing a real 1 TiB test dataset in CI.
- Persisting prompt, response, media bytes, tokenizer content, API keys, or other private payloads in logs or benchmark result facts.
- Keeping compatibility aliases for dataset.adapter, explicit reader selection, HuggingFace inline source blocks, configurable Hub priority, or ordering Selectors.

## Further Notes

- The highest existing seams are sufficient: Prepared Dataset lifecycle for acquisition/loading/normalization, Selection application for ordering/selection, LoadEngine for supply behavior, and Protocol encoding for end-to-end media.
- The current real-data baseline is machine-specific and diagnostic, not a qualification result: serial hash completed in about 3.97 seconds; current Directory Reader processed 5,752 of 9,600 files in 10 seconds after the hash pass.
- A direct PyArrow JSON Dataset scan rejected a real record because one nested message-content field changed between array and string. The official HuggingFace JSON loader also failed before yielding a row. The generic path must therefore preserve heterogeneous JSON explicitly rather than relying on default schema inference.
- The reference SWE-bench directory is external test data and must not be copied into the repository, Runtime Artifact release assets, logs, or result facts. Only anonymized structural fixtures belong in CI.
- The previous synthetic 10,000-file / 40 MiB case remains a useful fast staircase point, but it does not replace the 1.91 GiB external acceptance gate.
- The dependency and source-capability research produced for this effort is normative evidence for connector and engine choices; implementation should recheck pinned versions when updating the lock file.
- A local macOS cache-miss tracer on the external 9,600-file dataset completed bounded concurrent hash, recursive load, batch normalization, Prepared Dataset publication, preserve Orderer and first Selector in 8.28 seconds with a 447,217,664-byte process RSS high-water mark. This proves the local JSON-directory tracer on that machine; it is not a substitute for the required Linux cgroup `memory.current` qualification or the official-SDK, Tokenizer, media and supply tickets.
- The researched ModelScope release constrains HuggingFace `datasets` to a range that can conflict with the independently current HuggingFace SDK. Provider connectors must therefore be optional, capability-probed and isolated behind the Resource Acquisition seam; the implementation must not assume both packages can always share one dependency environment merely because both are installed in a development workstation.
