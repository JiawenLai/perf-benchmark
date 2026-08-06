# Performance Benchmarking Context

This context describes reproducible LLM inference workloads and the facts produced while executing
them. Its language separates workload demand, physical execution, admission, and later reporting.

## Language

**Logical Request**:
One workload demand derived from an independent item or one conversation turn, with one stable
identity and exactly one terminal outcome.
_Avoid_: Request attempt, HTTP request

**Attempt**:
One actual protocol execution of a Logical Request; a retry is a new Attempt for the same Logical
Request.
_Avoid_: Retry request, logical request

**Permit**:
A time-bound opportunity produced by an open-loop arrival process to admit one Logical Request.
_Avoid_: Request, token

**Rejected Request**:
A Logical Request terminated by admission before any Attempt starts.
_Avoid_: HTTP failure, unmet permit

**Deferred Request**:
A non-terminal Logical Request waiting for another admission opportunity.
_Avoid_: Rejected request, failed request

**Expired Request**:
A Deferred Request that reaches the Trial boundary without admission.
_Avoid_: Timeout attempt, rejected request

**Unmet Permit**:
A Permit that expires without admitting or rejecting a Logical Request.
_Avoid_: Rejected request, expired request

**Session**:
One stateful execution of a prepared conversation within a Trial. It executes one or more Turns in
order and preserves conversation continuity between them; an independent request is not a Session.
_Avoid_: Conversation trace, Independent Request, Logical Request

**Post-process Execution**:
One actual export or remote-sync invocation against persisted benchmark facts.
_Avoid_: Run output, current export state

**Eligible Unit**:
A prepared workload unit that remains available after the configured selection rules have been
applied for a Trial's data requirements.
_Avoid_: Selected request, measured request

**Warmup Unit**:
An Eligible Unit assigned exclusively to one Trial's warmup. A Warmup Unit may produce traceable
warmup facts, but it is never assigned to measured execution anywhere in the same Run.
_Avoid_: Measured Unit, cached first Turn

**Measured Unit**:
An Eligible Unit assigned to a Trial's measured execution. It is never a Warmup Unit in the same
Run, even when measured data is reused across Trials.
_Avoid_: Warmup Unit, successful request

## Data Resources

**Bundled Resource**:
An audited tokenizer or corpus asset shipped with the benchmark distribution so a supported workload can
start without contacting an external service.
_Avoid_: Download cache, user dataset

**Runtime Artifact Cache**:
A local copy of an external dataset or tokenizer acquired during preparation and reused only when its
declared source revision and content identity still match.
_Avoid_: Bundled resource, prepared dataset

**Hub Priority Policy**:
An explicit ordered choice of approved artifact sources for a run. It is part of reproducibility and is
never inferred from network location, timezone, or model-name similarity.
_Avoid_: Automatic region detection, mirror guess

**Tokenizer Match**:
An association between a target model identity and one exact tokenizer snapshot, including the evidence
that makes the association verified or unverified.
_Avoid_: Similar tokenizer, fallback tokenizer

**Dataset Compatibility Profile**:
The declared mapping from one public dataset schema to the canonical workload unit and its execution
semantics, including whether it is independent or conversational.
_Avoid_: Dataset name alias, raw dataset

**Run Provenance**:
The traceable fact set that identifies how one Run was prepared and executed, including its effective
execution configuration, Prepared Dataset and selection identity, frozen module and adapter bindings,
scheduling and formula contracts, and relevant runtime facts. Its canonical identity determines whether
an interrupted Run is retained for audit, but a new Run is required for every re-test.
_Avoid_: Run metadata, result schema, display summary

**Sweep Point Evidence**:
The versioned fact set produced by aggregating the Trials at one Sweep Point, including statistics,
qualification, availability, and valid, expected, and missing sample counts. It does not replace the
underlying Trial facts.
_Avoid_: Trial summary, display summary, metric formula

**Trial Preparation**:
The pre-runtime process that turns workload demand, warmup rules, and Selection requirements into
frozen Trial descriptions, Selection facts, and Trial Allocation facts before any Attempt or target I/O.
_Avoid_: Trial execution, runtime scheduling, measured phase

## Configuration and Dataset Generation

**Benchmark Case**:
A complete declared configuration for preparing and executing benchmark Trials, including target,
dataset, workload, selection, quality, and result destinations. It describes intended execution and is
not itself a Run or a result report.
_Avoid_: Run, result database, command plan

**Dataset Statistics**:
Descriptive facts about a prepared dataset, such as unit counts, token-length distributions, turns, and
rejections, produced without invoking the target service.
_Avoid_: Benchmark result, qualification evidence

**Explicit Synthetic Distribution**:
A declared distribution used to generate workload data without learning its parameters from another
dataset, including constant, uniform, normal, Poisson, Zipf, and custom weighted distributions.
_Avoid_: Empirical distribution, observed profile

**Empirical Dataset Generation**:
Generation of new workload data from distributions observed in a source dataset, including any
conversation shape and turn-growth relationships derived from that source.
_Avoid_: Fixed-length synthetic generation, dataset statistics

**Empirical Generation Plugin**:
An independently bound dataset-generation capability that derives and applies empirical distributions
from a source dataset; it is separate from explicit synthetic distributions and is not a CLI profile
creation step.
_Avoid_: Profile-generation command, synthetic-token mode
# Benchmark qualification additions

- Fixed workloads validate initial dataset/session cardinality before network I/O.
- Runtime tail underfill remains in overall facts and is excluded from occupancy steady windows.
- Capacity and sweep points require both an available steady window and healthy client diagnostics.
- Remote tokenizer/dataset resources are prepare-time, revision-pinned runtime-cache entries, never release assets.
- LongAlpaca, legacy/swift ShareGPT and OpenAI Responses are canonical plugins; SWE-Smith is excluded.
