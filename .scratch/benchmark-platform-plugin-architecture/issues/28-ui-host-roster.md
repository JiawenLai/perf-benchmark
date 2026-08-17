# 28 — 建立 UI Host 与已安装 UI 插件 roster

**What to build:** Web Host 从已安装插件 manifest 发现 UI 模块，并通过 typed Host API 挂载 routes、panels、charts 和 commands。

**Blocked by:** 04 — 建立已安装插件 catalog 与 manifest 校验; 10 — 实现 Web 控制面的 Run API; 11 — 通过 SSE 发布 Run 状态和持久化事件

**Status:** resolved

- [x] UI plugin roster 来源于已安装/allowlisted package。
- [x] UI 插件可以声明 route、panel、chart、table column 和 command。
- [x] UI 插件只能调用 typed Host API，不访问数据库或其他插件内部对象。
- [x] 浏览器不加载任意远程 JS URL。
- [x] UI roster 变化不会修改活动 Run Snapshot。

Evidence: `UIPluginRegistry` validates allowlisted manifests and freezes before
mounting; `UIHostApi` exposes contribution-only methods and rejects remote asset
URLs. Focused UI host tests pass. The registry is independent of RunSnapshot.
