---
status: accepted
---

# Select candidates before materializing workloads

A Prepared Dataset is a strict, self-contained, Selection-independent store of every Canonical Workload Record and Workload Candidate in the declared Dataset Selection Scope. One frozen Workload Construction adapter owns both candidate indexing and selected-candidate materialization. A single Selection module applies a declarative Selection Policy and derived Selection Demand to candidates; the adapter then materializes one Selection-specific Prepared Workload that multiple Trials may share, after which Trial Allocation only references its frozen ranks.

Only selected candidates incur target-dependent tokenization, media localization, Protocol capability validation, and complete request or session materialization unless a Selection Policy requires an exact candidate fact, in which case a dedicated immutable index such as Candidate Token Index is built for the complete universe. Prepared Media Store belongs to Prepared Workload, unresolved Media Locators and verified Media References are distinct, and Workload Feed reads only Prepared Workload. This decision requires complete versioned artifact identities and supersedes ADR-0048 and ADR-0050.

Prepared Workload completes every allocation-independent request template but does not store final Protocol
wire bodies. During Load Execution, the Protocol encoder combines a template with the allocated Trial's
request controls and any runtime Session context; authentication, headers, middleware, and serialization
remain outside data preparation.

Sweep Points share one Prepared Workload only when they share one Selection. Changing an input-token
predicate creates a distinct Selection and Prepared Workload, while changing only an output-token request
control reuses both artifacts and is applied by the Protocol encoder.

Prepared Workload is published atomically as a fixed Parquet directory containing `units.parquet`,
`turns.parquet`, `metadata.json`, and, when needed, a `media/` store. Workload Feed streams these relations
through DuckDB and Arrow and never reopens Selection, Prepared Dataset, Profile, or raw source artifacts.
