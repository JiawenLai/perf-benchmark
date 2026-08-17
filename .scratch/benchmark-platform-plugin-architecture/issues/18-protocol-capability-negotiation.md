# 18 — 统一 Protocol capability negotiation

**What to build:** Protocol Adapter 显式声明 text/image/audio/video/tools/streaming 等能力，并在 Run assembly 阶段完成兼容校验。

**Blocked by:** 05 — 让官方默认能力通过 Profile 模板显式装配; 13 — 让外部 Dataset Profile 进入 Canonical Dataset 准备主链

**Status:** resolved

- [x] Canonical Workload input kind 与 Protocol capability 在网络请求前校验。
- [x] 支持的模态、stream event、鉴权和 request controls 可查询。
- [x] 静态不兼容产生明确 preparation/assembly diagnostic。
- [x] Record-specific wire 不兼容留在 Protocol boundary。
- [x] 不存在丢字段、隐式降级或 fallback provider。

Evidence: `declared_protocol_capabilities()` exposes the frozen protocol contract;
assembly and canonical preparation validate input kinds before target I/O. Focused
capability, route-preflight, and multimodal tests pass.
