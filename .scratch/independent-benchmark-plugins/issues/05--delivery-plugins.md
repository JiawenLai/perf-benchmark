# 05 — Complete Delivery Plugins

**What to build:** installed Reporter, Exporter, and Result Sink capabilities activate independently
and process committed Result Projections without changing completed Run facts or requiring hidden
delivery companions.

**Blocked by:** 01 — Execute one independent Plugin Run end to end.

**Status:** done

- [x] Every installed Reporter, Exporter, and Result Sink identity owns a strict schema, manifest, executable factory, registration, lifecycle, and failure fate.
- [x] Multi-provider delivery Contract Bindings retain Benchmark Definition order deterministically.
- [x] Delivery consumes only committed facts or an identified Result Projection and never rewrites authoritative Run facts.
- [x] Required and optional Activation failures follow their declared scope and criticality without fallback providers. (`tests/test_delivery_activation_criticality.py`; `_post_process_projection` honors criticality.)
- [x] Result Sink retry creates a new delivery execution and never reruns measured load.
- [x] Each Delivery Plugin has an end-to-end projection-to-output conformance test.
- [x] Existing report, export, outbox, remote-sync, and post-process behavior remains unchanged.
