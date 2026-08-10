# ADR-0004: Separate Bundled and Runtime Resource Policies

- 状态：Accepted
- 日期：2026-08-02

内置 tokenizer 和小型 corpus 继续作为经过审核的 Bundled Resource 随制品发布，以保证离线启动和
token 计数复现；缺失的公开数据集或 tokenizer 只在 prepare 阶段下载到独立的 Runtime Artifact
Cache，不进入 wheel、Docker 或 Helm 制品。下载必须使用显式 Hub Priority Policy，解析并记录不可变
revision、文件内容 hash、来源和许可证；不根据网络地域猜测，不用名称相似的资源静默替代，Hub
不可用或完整性校验失败时以包含来源、脱敏 revision identity 和失败阶段的明确错误终止。

配置中的 revision 统一称为 `requested_revision`；Hub metadata 证明的不可变 commit/SHA 统一称为
`resolved_revision`。Provider SDK 管理的 Runtime Artifact cache metadata 必须同时记录二者，且复用
已下载字节时同时校验 Hub、repository、适用的 subset/split、acquisition policy、信任/文件策略和
内容 SHA-256。这里的 metadata 只负责物理资源缓存的完整性，不是 Dataset Preparation manifest、
Prepared Dataset 身份或可复现性证明。ModelScope 不能提供 commit/SHA 证据时，该 Hub 在 resolve
阶段失败并按 Hub Priority Policy 尝试下一项。
