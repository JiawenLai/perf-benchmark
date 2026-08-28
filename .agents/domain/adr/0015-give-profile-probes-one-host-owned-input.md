---
status: superseded
superseded_by: ADR-0060
---
# Give profile probes one host-owned input

The host constructs one immutable, versioned, and bounded Dataset Probe containing source identity, resolved physical format, selected-file facts, Arrow schema, and deterministic Arrow samples, then passes that identical value to every installed Dataset Compatibility Profile. A Profile probe is a pure function of this value: it cannot reopen files, access a network, expand sampling, tokenize content, inspect workload or protocol configuration, or persist side effects. Centralizing I/O and bounds in the Dataset Loading Chain makes Profile results reproducible and comparable while preventing repository-external Profiles from reversing the Loader-to-Profile dependency direction.
