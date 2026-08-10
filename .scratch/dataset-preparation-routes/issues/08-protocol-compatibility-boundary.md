# 08 - Protocol Compatibility Boundary

**What to build:** Make Prepared Dataset and Workload Materialization Protocol-independent while moving
static input-kind checks to Run assembly and record-specific wire validation to the selected Protocol encoder.

**Blocked by:** 07 - Fixed Workload Construction and Conversation Partition.

**Status:** ready-for-agent

- [ ] Run assembly rejects an unsupported canonical input kind before Trial preparation or target I/O.
- [ ] Protocol encoders consume canonical or prepared workload structures and never import Profiles, Loaders,
      Normalizers, or raw source rows.
- [ ] Record-specific unsupported message, tool, media, or content structures raise terminal protocol
      encoding errors immediately before transmission.
- [ ] Protocol failures are not Normalization Rejections, target-service failures, Profile fallback, or
      renormalization triggers.
- [ ] Canonical Tool Definitions, Tool Calls, Tool Results, Content Parts, and Media Locators survive until
      the encoder makes the provider-specific decision.
- [ ] Existing OpenAI Chat, Responses, completion, vector, and media request tests remain behaviorally green.
