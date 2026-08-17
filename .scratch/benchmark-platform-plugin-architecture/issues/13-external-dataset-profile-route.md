# 13 — 让外部 Dataset Profile 进入 Canonical Dataset 准备主链

**What to build:** 让一个外部 typed ProfileDefinition 通过现有 canonical record sink 生成 Prepared Dataset，不把 source-specific 语义带入核心。

**Blocked by:** 04 — 建立已安装插件 catalog 与 manifest 校验; 05 — 让官方默认能力通过 Profile 模板显式装配

**Status:** resolved

- [x] 外部 Profile 通过既有 typed ProfileDefinition 机制注册。
- [x] Reader/Normalizer/Builder 结果进入 Canonical Record Sink 和 Preparation Journal。
- [x] Prepared Dataset 保持有界内存、缓存身份和原子发布。
- [x] Profile 不依赖 Web、LoadEngine 或 Protocol 实现。
- [x] source-specific 字段不会泄露到核心 Workload View 之外。

## Answer

Satisfied by the existing typed `ProfileDefinition`/entry-point discovery and canonical preparation
route. Profile lifecycle, binding, canonical sink, bounded preparation, and protocol preflight tests
pass without introducing a second loader framework.
