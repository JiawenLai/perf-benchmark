# Compose independent benchmark plugins through chassis contracts

Status: accepted

> ADR-0094 supersedes the Descriptor / Activation / Binding object model, family abstract bases, and dedicated
> Loader discovery described below. Plugin independence and Chassis ownership remain in force.

The Benchmark Chassis owns all experiment invariants: Run/Trial/Session/Attempt lifecycle, allocation,
scheduling, durable authoritative facts, result projection, resource bounds, and frozen provenance. Only
complete user-selectable capabilities are Plugins. A Plugin is one independently deployable in-process Python
distribution, one configuration root, one lifecycle scope, and one failure fate; its package registers exactly
one canonical Plugin identity through the `perf_benchmark.plugins` entry-point group. Policies and Components
remain private implementation parts, not Plugin categories.

A Host Definition contains explicit `host` Activations for a long-lived process. A Benchmark Definition contains
Chassis configuration plus explicit `run` and `execution` Activations. Every Activation has a unique `name`,
canonical `plugin` identity, optional criticality, and one Plugin-owned strict config. The Host validates and
normalizes this configuration before I/O, freezes the Plugin Set and Contract Bindings in Run provenance, and
never performs transitive activation, auto-selection, fallback, migration, or compatibility conversion. The same
installed Plugin may be activated more than once, but Activations cannot refer to each other directly.

Slots become Host-owned binding rules for versioned Typed Host Contracts, rather than Plugin categories.
Plugins may implement several existing Chassis Contracts only when those surfaces share one user capability,
configuration root, lifecycle, and failure fate. Exclusive Slots require exactly one explicit provider; multi-
provider Slots preserve Activation order. Plugin Packages may depend on public Chassis contracts and ordinary
libraries but never another Plugin Package; cross-capability data moves only through Chassis-owned contracts,
events, or artifact references. New Contracts are added by the Chassis first, not invented by Plugins.

This deliberately does not copy Cordis's everything-is-a-plugin or dynamic service-injection model. There is no
hot installation, unloading, permission system, external Plugin process runtime, or Plugin dependency resolver;
catalog discovery occurs at process start and changes take effect only after restart. Dataset (Activation
compiles to `DatasetConfig` only; Loading and Profile Normalizers stay Chassis/Profile-owned), Workload,
Protocol, Selection, Telemetry, Analyzer, Exporter, Reporter, and Result Sink are Plugin boundaries when they
meet the four boundary tests. The Transport Runtime, Dataset Loading Module, and Authoritative Fact Store remain
Chassis infrastructure; Result Sink Plugins deliver already committed projections and never own facts.

Current built-in Dataset Plugins are one Python package per Profile shape. Each
package subclasses the Dataset family abstract class and implements its required
properties; the Chassis compiles Activation config into `DatasetConfig` and
publishes the Profile Normalizer. Independence remains configuration- and
dependency-level.

> The previous closing paragraph (thin registry descriptors, deferred per-shape
> packages) is superseded by ADR-0092.
