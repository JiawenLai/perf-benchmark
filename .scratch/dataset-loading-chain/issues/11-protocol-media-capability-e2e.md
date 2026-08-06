# 11 - Protocol media capability and request E2E

**What to build:** Declare protocol media capabilities and prove compatible image, audio, and video content reaches the real request encoder and target body.

**Blocked by:** 10 - Canonical multimodal preparation and Media Store.

**Status:** complete

- [x] Protocols declare media kinds, placements, counts, combinations, and wire limits.
- [x] Prepare validates the smaller of Dataset and Protocol safety limits before target I/O.
- [x] Chat, Responses, and Audio-compatible encoders produce actual requests referencing the intended media.
- [x] Unsupported placement, kind, format, size, or combination fails before network traffic.
- [x] Provenance records media identities only and never persists binary/base64 payloads.
