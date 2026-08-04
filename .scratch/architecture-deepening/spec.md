# Architecture Deepening: Resource, Dataset, Provenance, and Protocol Seams

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

作为性能测试工具的维护者，我需要在不改变现有运行语义、结果事实或部署契约的前提下继续演进四类高风险实现。当前 Runtime Artifact acquisition、Prepared Dataset lifecycle、Run Provenance/resume identity 和 SSE framing 都把复杂 implementation 分散在多个调用方或 adapter 中。

这种形状带来四类摩擦：

- Tokenizer 与 Dataset acquisition 分别复制 Hub Priority Policy、immutable revision 解析、cache confinement、manifest 校验、失败回退、临时目录清理和原子发布；安全修复需要同时修改两条路径。
- Prepared Dataset 的调用方接收 pipeline、prepare config 和 Prepared Dataset 三元组，只为了在 finally 中释放 cache；run、normalize、stats、generation profile 与测试分别记住同一生命周期顺序。
- application 构造大型 Run manifest，而 results ingestion 另行挑选 resume identity 字段，并在后续路径补写 allocation/scheduling 事实；恢复正确性依赖两个 module 通过未类型化 dict 保持同步。
- Chat、Completions 与 Responses adapter 重复实现 byte buffer、CRLF 规范化、SSE frame splitting、data 行提取和残帧检测；协议完成语义不同，却与 framing mechanics 交织。

这些浅 interface 让行为变化、错误诊断、测试和审计事实分散。用户需要更 deep 的 module seam，使复杂性集中、调用方获得更高 leverage、维护变化拥有更好 locality，同时保持大数据有界内存、可复现性、prepared/selection 可追溯性和完整结果持久化。

## Solution

以四阶段、行为保持的内部重构深化上述 module。每个阶段先在最高可用 seam 建立外部行为测试，再迁移真实调用方，最后删除旧 implementation；不保留永久兼容 facade 或在旧代码外叠加透传层。

### Phase 1: SSE framing module

建立共享的 SSE framing module，向协议 adapter 提供不可变 SSEFrame 事实：事件名称（可选）、原始 data bytes 和接收 offset。该 module 拥有 byte buffer、CRLF/line ending 规范化、双换行分帧、comment/event/data 行解析、多 data 行拼接、JSON 前的 payload 保留以及 incomplete frame 错误。

Chat、Completions 和 Responses adapter 继续拥有 JSON 解析、领域事件映射、错误事件和 terminal semantics。Chat/Completions 的 [DONE] 或 event: done、Responses 的 response.completed/failed/incomplete 不进入 framing interface。received_offset_ns 由 framing module 传递，adapter 不重新猜测时间。

### Phase 2: Runtime Artifact acquisition module

建立跨资源的 Runtime Artifact acquisition module，调用方只使用一个最小 acquisition interface 和不可变 receipt。module 统一拥有 Hub Priority Policy 顺序与回退、immutable resolved revision 证据、cache identity/namespace、confinement、临时 attempt、adapter download orchestration、revision/content verification、manifest、并发发布、原子发布和 cleanup。

外部 seam 按资源类型保留两个真实 adapter：Tokenizer resource adapter 和 Dataset resource adapter。HuggingFace、ModelScope、filesystem 等 ports 留在 implementation 内部，不泄漏到 application。Tokenizer adapter 保留 allow-pattern 与 tokenizer file-tree/fingerprint 语义；Dataset adapter 保留流式记录读取和有界内存 JSONL materialization。

receipt 暴露资源消费路径、artifact kind、Hub、requested/resolved revision、content fingerprint 和必要 identity；不暴露 manifest path、cache namespace、generation 命名或临时目录布局。Runtime Artifact Cache 与 Bundled Resource 继续严格分离。

### Phase 3: Prepared Dataset lifecycle module

建立 application 层的 Prepared Dataset lifecycle module；底层 pipeline 仍负责 reader、normalizer、builder、freeze 和实际 prepare implementation。调用方通过一个作用域获得 Prepared Dataset，不再持有 pipeline、prepare config 或 raw release bookkeeping。

作用域覆盖最后一个消费者：完整 Run 从 prepare 贯穿 trial assembly、preflight 和全部 trial；normalize 覆盖读取和原子输出；stats 覆盖统计查询；generation profile 覆盖 profile 构建。作用域不隐式重新 prepare，运行期只读已冻结 Prepared Dataset。

退出语义保持现有 cache policy：run-scoped 删除 Prepared Dataset SQLite，reuse 保留 cache。cleanup 幂等且可观察。没有主体异常时 cleanup failure 抛出；已有主体异常时主体异常优先，cleanup failure 通过 chaining/附加 diagnostics 保留，不覆盖根因。

### Phase 4: Run Provenance module

建立 application 层 Run Provenance module，拥有完整 provenance 的构造、canonical identity 派生、resume 比较、脱敏持久化表达以及 allocation/scheduling 等后续事实追加；SQLite connection、transaction、run/trial 状态和 event ingestion 仍由 results persistence module 拥有。

完整 Run Provenance 保留现有 manifest 的审计事实。canonical identity 是同一 provenance 的受控派生投影，集中 execution config、Prepared Dataset/snapshot、dataset identity、selection identity、module/adapter graph、trial plugins、scheduling/projection/formula contracts 和 tool version 等 load-bearing 规则。不得修改 canonical v5 schema、指标公式或迁移策略。

### Unified errors

增加不依赖 I/O、SQLite、Hub SDK 或 CLI 的 canonical errors interface。错误包含稳定 code、stage、retryable、fallback、脱敏 context 和 cause chain。先覆盖四个新 deep module 及其直接调用方，不把所有普通参数校验的 ValueError 一次性替换成统一 errors。

核心分类包括 ConfigurationError、ResourceAcquisitionError、ResourceRevisionError、ResourceCacheIntegrityError、ResourcePublicationError、DatasetPreparationError、DatasetStorageLimitError、LifecycleCleanupError、RunProvenanceError、ResumeIdentityMismatchError、ProtocolError、SSEFramingError 和 PersistenceError。Runtime Artifact 的多 Hub 尝试以结构化 attempt 列表聚合，不依赖 Python 3.10 的 ExceptionGroup；每个 attempt 记录 hub、stage、code、fallback decision 和脱敏 context。

## User Stories

1. As a benchmark maintainer, I want Runtime Artifact acquisition policy in one deep module, so that cache safety fixes have locality.
2. As a benchmark maintainer, I want Tokenizer and Dataset to remain two resource adapters, so that their resource semantics stay explicit.
3. As a benchmark operator, I want Hub Priority Policy order and fallback to remain deterministic, so that repeated preparation is reproducible.
4. As a benchmark operator, I want an immutable resolved revision to be proven before download, so that a moving branch cannot silently change a Runtime Artifact.
5. As a security reviewer, I want cache namespaces and temporary attempts confined to the Runtime Artifact Cache, so that path traversal and symlink escapes are rejected.
6. As a benchmark operator, I want downloaded content to be checked against resolved revision and content identity, so that corrupt artifacts are never reused.
7. As a benchmark maintainer, I want atomic publication and cleanup owned by one module, so that partial generations cannot become reusable cache entries.
8. As a tokenizer user, I want a verified tokenizer receipt, so that token counting does not read cache manifests.
9. As a dataset user, I want a materialized dataset receipt, so that readers do not know cache layout.
10. As a benchmark maintainer, I want Prepared Dataset acquisition and release owned by one lifecycle module, so that every caller follows one ordering.
11. As an operator, I want one Prepared Dataset scope to cover the Run through its last consumer, so that the frozen snapshot stays available.
12. As an offline command user, I want normalize, stats, and generation profile to release resources automatically, so that commands do not leak SQLite files.
13. As an operator, I want reuse and run-scoped cache policy behavior preserved, so that cleanup remains predictable.
14. As a failure analyst, I want cleanup errors observable without replacing the primary error, so that root-cause diagnosis remains stable.
15. As a reproducibility analyst, I want one Run Provenance module to construct and compare identity, so that begin and resume cannot drift.
16. As an operator, I want complete Run Provenance facts retained, so that reports explain how a Run was prepared and executed.
17. As an operator, I want changes to execution config, snapshot, dataset, selection, module graph, plugins, contracts, formulas, or tool version to reject resume, so that incompatible facts are never overwritten.
18. As a results maintainer, I want SQLite transactions and statuses to remain in persistence, so that Run Provenance is not a database facade.
19. As a protocol maintainer, I want one SSE framing implementation shared by Chat, Completions, and Responses, so that framing fixes have leverage.
20. As a protocol maintainer, I want SSEFrame to preserve raw bytes, event names, and received offsets, so that adapters do not guess transport facts.
21. As a protocol maintainer, I want framing to reject incomplete frames, so that truncated streams do not become successful responses.
22. As a Chat maintainer, I want [DONE] and event: done semantics to remain in the Chat adapter, so that framing stays protocol-neutral.
23. As a Responses maintainer, I want response.completed, failed, and incomplete semantics to remain in the Responses adapter, so that terminal rules stay explicit.
24. As a test author, I want tests to cross the highest seam, so that private buffers, cache paths, and dict order are not locked in.
25. As a test author, I want resource tests to assert receipts, fallback outcomes, and error facts, so that manifest layout is not a public contract.
26. As a test author, I want lifecycle tests to assert release policy and failure precedence, so that try/finally details are not the test surface.
27. As a test author, I want provenance tests to assert canonical identity and persisted facts, so that manifest construction order is not the test surface.
28. As a release engineer, I want each phase to pass focused tests before the next phase, so that regressions remain localizable.
29. As a release engineer, I want replaced implementation and private-seam tests removed, so that competing seams cannot diverge.
30. As a performance engineer, I want resource preparation, dataset reading, and SSE framing to remain bounded, so that scale does not cause linear process memory growth.
31. As an operator, I want CLI, TOML, Docker, Helm, reports, remote sync, schema, and formulas unchanged, so that architecture work needs no operational migration.
32. As a domain analyst, I want Logical Request, Attempt, Permit, Session, Prepared Dataset, Runtime Artifact, Run Provenance, and Post-process Execution meanings preserved, so that the ubiquitous language remains stable.

## Implementation Decisions

- This is a conservative, behavior-equivalent internal refactor.
- Use the highest existing external seams; add only Runtime Artifact acquisition, Prepared Dataset lifecycle, Run Provenance, and SSE framing.
- Place shared Runtime Artifact acquisition in a resource-oriented module; keep Tokenizer and Dataset resource adapters separate; keep Hub/filesystem ports internal.
- Place Prepared Dataset lifecycle and Run Provenance in application orchestration; keep dataset build implementation in the dataset pipeline and SQLite persistence in results.
- Place SSE framing in protocols; do not move transport mechanics into core domain runtime.
- Use a minimal acquisition interface with immutable request/receipt facts; do not expose manifest paths or cache layout.
- Use a scope-owned Prepared Dataset lease; preserve reuse versus run-scoped release semantics; do not add implicit re-preparation or a new use-after-close rule.
- Model Run Provenance as complete facts plus a canonical identity projection; keep persistence timing and transactions outside provenance.
- Model SSE framing as immutable frames with optional event name, raw bytes, and received offset; keep JSON decoding and terminal semantics in protocol adapters.
- Define canonical errors with stable code, stage, retryable/fallback decisions, redacted context, and cause chain. Migrate the four new modules and direct callers first; retain compatibility for existing named error classes.
- Preserve Bundled Resource versus Runtime Artifact Cache separation, Logical Request versus Attempt versus Post-process Execution separation, canonical result schema, and formula semantics required by the ADRs.
- Implement phases in this order: SSE framing, Runtime Artifact acquisition, Prepared Dataset lifecycle, then Run Provenance.
- Within each phase, write contract tests, migrate one real caller or adapter at a time, delete replaced implementation and private-seam tests, then run focused and regression checks.
- Do not create a temporary compatibility facade, generic strategy-object public interface, four-way Hub/resource adapter matrix, or broad exception migration.

## Testing Decisions

- The interface is the test surface. Assert observable behavior, facts, error codes/stages, fallback decisions, terminal outcomes, and ownership; do not inspect private collections, cache naming, manifest paths, byte buffers, or dict insertion order.
- Framing tests cover fragmented chunks, CRLF, comments, multiple data lines, non-JSON markers, malformed payloads, incomplete frames, and offsets; use existing Chat, Completions, and Responses decoder tests as prior art.
- Runtime Artifact tests cover immutable revision evidence, ordered Hub fallback, cache reuse, identity mismatch, confinement/symlink rejection, content mismatch, atomic publication, cleanup, redaction, and aggregated attempts; use tokenizer repository and HuggingFace reader cache tests as prior art.
- Prepared Dataset lifecycle tests cover scope ownership, last-consumer lifetime, reuse/run-scoped release, idempotent cleanup, primary-error precedence, cleanup diagnostics, and read-only streaming; use component-freeze, dataset plugin assembly, dataset tools, stats, and generation profile tests as prior art.
- Run Provenance tests characterize the complete manifest, canonical identity stability, resume acceptance/rejection, controlled allocation/scheduling append, redaction, and preservation of result facts; use application manifest, health diagnostics, config/resume, and ingestion tests as prior art.
- Error tests assert typed class, stable code, stage, retryable/fallback flags, redacted context, and cause chaining; human-readable message text is secondary.
- Replace private-implementation tests with public-seam behavior tests after each migration.
- After every phase run focused tests, Ruff, compileall, diff check, import-boundary checks, and eventually the complete non-E2E suite. Docker/network/MySQL/model E2E remains outside this spec unless explicitly authorized.
- Verify bounded memory and production AST/code-size behavior; abstractions must delete duplication rather than merely add layers.

## Out of Scope

- Changing CLI commands, TOML fields, defaults, Docker images, Helm defaults, release assets, or deployment behavior.
- Changing Runtime Artifact versus Bundled Resource policy, Hub Priority Policy semantics, revision matching, or tokenizer matching.
- Changing Prepared Dataset cache policy, Selection semantics, prepared schemas, normalization, or runtime read-only behavior.
- Changing Run Provenance facts, result schema versions, formulas, report columns, projection semantics, remote sync, or migration strategy.
- Reintroducing mode-specific schedulers, collapsing Logical Request/Attempt/Post-process Execution, or modifying the unified load-engine scheduling ADR.
- Making SSE framing decide protocol completion or domain event meaning.
- Introducing a public four-way Hub/resource adapter matrix or exposing third-party SDK ports to application callers.
- Migrating every existing ValueError and RuntimeError to the new errors module.
- Adding a global use-after-close rule for reuse Prepared Dataset files.
- Running network, Docker, model-download, MySQL, or production-data operations.
- Committing, pushing, or publishing generated databases, profiles, logs, or cache artifacts.

## Further Notes

- Run Provenance is a confirmed domain term and has been added to the project glossary without implementation details.
- The candidates were selected using recent change hotspots, existing adapters, ADR constraints, and the deletion test; large files were not split merely for size.
- SSE framing is the recommended first implementation because it has the smallest seam and can prove replace-don't-layer through measurable deletion of duplicated transport code. Runtime Artifact acquisition follows because it centralizes safety-critical reproducibility policy across two real resource adapters.
- Blocking cache and preparation work must remain outside the event loop through the existing thread boundary; runtime consumes frozen facts only.
- If implementation reveals a hard-to-reverse trade-off about error persistence, schema representation, or adapter ownership, record a separate ADR instead of expanding this spec.
