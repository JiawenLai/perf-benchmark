# DeepSeek Harness 架构分析

> Agent 内部调研快照，不是当前产品架构契约。

> 调研日期：2026-08-14
>
> 证据范围：DeepSeek Harness 官方仓库当前 `master` 源码、官方架构文档和 Cordis 官方源码。本文只提取可迁移的架构模式，不把 Agent runtime 直接当作 benchmark runtime。

## 1. 启动与组合

`apps/cli/src/bin.ts` 只负责解析 launcher mode，然后动态导入 `profile-boot` 或 `plugin` runner。`profile-boot.ts` 负责读取 profile、按 `dsh.profile.bundles` 顺序加载 bundle patch，再叠加 profile patch、home patch 和命令行 overlay，最后由 `app-boot` 的 `boot()` 挂载 Cordis entry tree。

每个 bundle 是一个带有 `dsh.bundle.patch` 的 npm package；profile 只保存有序 bundle 名称和用户 patch。`packages/bundle/base` 提供共享能力，`packages/bundle/web-app` 和 `packages/bundle/headless` 分别增加 Web/HTTP/browser 或 one-shot runner。Web 与 headless 因此共享 base，而不是维护两套业务实现。

来源：

- [CLI bin](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/src/bin.ts)
- [profile boot](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/src/profile-boot.ts)
- [app boot](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/boot/app-boot/src/index.ts)
- [profile loader](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/boot/app-boot/src/profile.ts)
- [base bundle](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/base/cordis.patch.yml)
- [web bundle](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/web-app/cordis.patch.yml)
- [headless bundle](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/cordis.patch.yml)

## 2. Web 与 host/client 分层

Web bundle 将 host 与 browser 拆开：`host/apiproxy` 维护 transport-independent API contract 和 host implementation，`host/webserver` 提供 HTTP carrier，`host/frontend-static` 提供 SPA 静态文件；client packages 提供 browser connection、remote API、runtime 和 UI plugins。

API contract 可以在 browser 中导入，carrier 只负责 HTTP/SSE/fetch 传输。Host API 不直接暴露 Cordis 内部对象，而是暴露 RPC/Remote contract、schema、错误码和事件帧。Headless bundle 不装 Host、HTTP 或 browser，直接调用 Agent/Session core。

来源：

- [host README](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/host/README.md)
- [API proxy README](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/host/apiproxy/README.md)
- [web bundle](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/web-app/cordis.patch.yml)
- [headless bundle](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/cordis.patch.yml)

## 3. Plugin 不是无类型 hook

插件通过 Cordis `provide/inject` 声明服务和依赖，Fiber 管理激活、失败、卸载和 effect disposer。Web 中的 directory picker、storage、session projection、telemetry、API gateway、UI panels 都是独立插件；同一 capability 可以有多个 provider，由 profile 组合决定实际实现。

`session-projection` 是一个很值得借鉴的深模块：插件只提供纯 `init/apply/view/stateVersion` 数学定义，框架负责订阅事件、按 session watermark 驱动、缓存 checkpoint 和向 client 通知。这样 domain plugin 不拥有事件订阅和传输细节。

来源：

- [Cordis core](https://github.com/cordiverse/cordis/tree/master/packages/core/src)
- [session projection](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/session/session-projection/src/index.ts)
- [session stats plugin](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/session/session-stats/src/index.ts)

## 4. 可迁移到 perf-benchmark 的部分

建议保留当前 `PluginRegistry + Slot + ComponentGraph`，吸收四个机制：

1. 给 binding 增加 `requires/provides/lifecycle/criticality`，在 ComponentGraph 构建时做拓扑和 capability 校验。
2. 给 plugin instance 统一 `start -> disposer/close` 生命周期，用 AsyncExitStack 管理 HTTP client、collector、sink 和 watcher。
3. 把 result projection 设计成纯 `init/apply/view/stateVersion` 单元；框架负责从 committed facts 驱动、checkpoint 和订阅。
4. Web/control plane 使用有 schema 的 API contract + carrier；浏览器不读取 plugin 实例或 SQLite 内部对象。

推荐宿主层：

```text
perf-benchmark-base
  dataset / protocol / workload / engine / facts / projection
perf-benchmark-web-app
  web host / API carrier / job manager / UI panels
perf-benchmark-headless
  CLI / one-shot runner / exit code / console reporter
```

每个 Run 仍必须重新解析配置并冻结自己的 ComponentGraph。Web 进程可以长期运行，但 Web 操作不能在 measured Trial 中动态替换 plugin。

## 5. 不应照搬的部分

- Cordis Proxy service lookup 不应进入 LoadEngine request hot path；当前 engine 应继续使用显式依赖。
- Cordis 的动态 Fiber reload/HMR 适合 Web/control 开发体验，不适合 measured Trial。
- 通用 waterfall/interceptor 不应被允许任意修改已经冻结的 RequestSpec。
- Cordis 的 TypeScript in-process plugin 机制不能直接覆盖 Python/Go；跨语言 runtime 应使用明确的外部进程 contract。
- Web API、SQLite facts、result projection 和 benchmark event 需要独立 schema，不能把浏览器传输帧当作事实库。

## 6. 对应的 benchmark 分层

```text
BootstrapContext
  discover plugins, load profile/bundle, validate config
  → frozen RunContext
      ComponentGraph, manifest, capabilities, resource owners
      → TrialContext
          LoadEngine, RequestExecutor, observers, facts writer
          → committed benchmark events
              metric projections / Web SSE / TUI / reports
```

Bootstrap 可以动态组合；Run/Trial 必须冻结。这样可以获得 Cordis 的组合性和资源生命周期，同时保持 benchmark 的确定性、低开销和可比较性。
