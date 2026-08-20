# Official Plugin bundle is packaging only

Status: accepted

Official Plugin implementations remain in the Benchmark Chassis repository under the direct
`perf_benchmark/plugins/{dataset,workload,protocol,selection,delivery}` tree and may be published together in
the official distribution to keep the maintained product coherent. This is only a source and packaging boundary:
each official Plugin keeps its own canonical identity, strict configuration, lifecycle, failure fate, manifest,
factory, and conformance cases, and the Catalog binds Activations independently. Third-party Plugins use the same
contracts and discovery rules through separately installed distributions; neither official bundling nor external
packaging creates implicit activation or a runtime Plugin dependency.
