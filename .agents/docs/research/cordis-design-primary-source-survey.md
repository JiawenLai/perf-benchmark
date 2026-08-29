# Cordis 设计与实现调研（官方一手资料）

> Agent 内部调研快照，不是当前产品架构契约。

调研基线：`cordiverse/cordis` 仓库提交 [`8cc9e33`](https://github.com/cordiverse/cordis/tree/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4)，读取范围为官方 README、`packages/core/src`、loader/group/include/timer/hmr 源码及 core tests。Cordis README 将项目定义为 “A Meta-Framework of Spatiotemporal Composability”，同时明确 API 仍在活跃开发、可能变化；因此下文把它视为可借鉴的实现模式，不视为稳定标准。[README](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4)

## 1. 核心设计理念

### 1.1 Context 是可扩展的作用域，不是简单的容器

`Context` 初始化 `Fiber`、`ReflectService`、`RegistryService`、`EventsService` 和 `LoggerService`，并通过 Proxy 将服务访问、事件、插件和 effect 绑定到当前上下文。[context.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/context.ts)

`extend(meta)` 创建带原型链的子 Context；`isolate(name, label)` 为服务名建立隔离标签；具有相同标签的隔离上下文可以共享同一服务实现，不同标签则不匹配。服务依赖查找会沿 Fiber/Context 链向上查找，并用隔离 key 阻止跨隔离访问。[context.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/context.ts)、[reflect.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/reflect.ts)、[isolate.spec.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/tests/isolate.spec.ts)

### 1.2 Plugin 是 Fiber，服务可动态出现、消失和重载

插件可以是函数、构造器或带 `apply` 的对象；可声明 `Config`、`inject`、`provide` 和 `intercept`。`RegistryService.plugin()` 为每次安装创建一个 Fiber；同一个插件实现由 Runtime 记录多个 Fiber 实例。插件只有在其注入依赖可用时才进入 ACTIVE，依赖消失时进入 UNLOADING，依赖恢复时重新加载。[registry.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/registry.ts)、[fiber.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/fiber.ts)、[service.spec.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/tests/service.spec.ts)

这是一种“服务依赖图 + 运行时作用域”的模型，而不是启动时一次性构造、运行期间永不变化的对象图。

### 1.3 Effect 是资源生命周期的原语

`ctx.effect(execute, label)` 接受同步/异步函数、迭代器或异步迭代器；执行体产生 disposer，disposer 按注册的逆序执行，且重复 dispose 是幂等的。异步 effect 在尚未完成时被 dispose，会等待/中止后续产出；effect 还保留 label 和嵌套 children 元数据，供诊断。[fiber.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/fiber.ts)、[dispose.spec.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/tests/dispose.spec.ts)

插件初始化、事件监听、服务提供、timer、logger exporter 等都通过 effect 注册，因此“安装”和“清理”是同一个生命周期合同。[events.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/events.ts)、[timer](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/timer/src/index.ts)、[logger.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/logger.ts)

## 2. 事件、waterfall 与生命周期

`EventsService` 提供六种 dispatch 语义：`emit`（同步逐个调用）、`parallel`（全部并发并聚合错误）、`serial`（按顺序 await，遇到非空结果 bail）、`bail`（同步短路）、`waterfall`（责任链，listener 决定是否调用 next）以及 `on/once` 注册。[events.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/events.ts)、[events.spec.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/tests/events.spec.ts)

事件 listener 带 `global`、`prepend` 选项，并按调用方 Context 的 isolate filter 过滤。事件注册本身是 effect，因此插件 dispose 自动移除 listener。`internal/get`、`internal/set`、`internal/update`、`internal/service`、`internal/status` 等内部事件承担服务解析、配置更新、状态变化和扩展点职责。[events.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/events.ts)、[reflect.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/reflect.ts)

Fiber 状态为 `PENDING → LOADING → ACTIVE`，也可能进入 `FAILED`、`UNLOADING`、`DISPOSED`。依赖或配置变化不会直接替换对象，而是改变 epoch，触发 `_reload()` / `_unload()`；`await()` 等待 inertia 完成。[fiber.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/fiber.ts)

## 3. 依赖注入与可见性

插件通过静态 `inject` 或 `ctx.inject()` 声明服务依赖。服务通过 `ctx.reflect.provide()` 注册，服务可选 `check()` 判断自身是否可用；依赖不满足时消费者保持非 ACTIVE。配置通过 Context 的 intercept 原型链合并，支持按作用域覆盖。[registry.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/registry.ts)、[service.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/service.ts)

Context Proxy 和 traceable proxy 会把服务调用的 caller/shadow context 传递下去，使同一个服务对象在不同作用域调用时仍能看到正确的上下文。[reflect.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/reflect.ts)、[shadow.spec.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/tests/shadow.spec.ts)

## 4. Loader、配置树与热重载

官方 loader 在 Context/Fiber 之上建立 EntryTree：配置 entry 可以嵌套 group、禁用、注入和按 id patch；entry 的 `update()` 会计算配置 diff，触发 partial dispose、context patch 和 fiber update。[loader/index.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/loader/src/index.ts)、[entry.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/loader/src/config/entry.ts)、[tree.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/loader/src/config/tree.ts)

HMR 会分析 ESM 依赖图，决定哪些插件可局部重载；重载失败会回滚模块缓存，并用旧 Fiber 配置重新创建插件。框架依赖变化则触发全量退出。[hmr/index.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/hmr/src/index.ts)

## 5. 性能与并发假设

源码没有声明压测吞吐目标，也没有把 Fiber 调度设计成多线程/多进程执行器。事件 `emit`、`serial`、`bail`、`waterfall` 都在当前 JavaScript 调用栈中执行；只有 `parallel` 使用 `Promise.allSettled` 并发 listener。[events.ts](https://github.com/cordiverse/cordis/blob/8cc9e33fab69e2d0476d126baaf2acb24e6a6ab4/packages/core/src/events.ts)

因此 Cordis 的并发假设是“异步 I/O 组合 + 生命周期协调”，不是“高精度 arrival clock + 高频请求调度”。它适合作为控制面/插件宿主，不应直接替换当前 `LoadEngine` 的唯一调度循环。

## 6. 对当前项目的可借鉴点

当前项目已有 [Plugin Host](../../perf_benchmark/plugins/host/catalog.py)、[PluginGraph](../../perf_benchmark/application/composition/assembly.py)
和 [LoadEngine](../../perf_benchmark/engine/kernel/load_engine.py)。建议借鉴以下有限部分：

1. **把插件资源声明和清理统一为生命周期合同。** 为 telemetry collector、Web route/panel、协议连接器等插件增加明确的 `start/stop` 或 async context 生命周期；失败时记录 `failed/unavailable`，不要静默替换实现。可参考 Cordis effect 的逆序、幂等清理语义。
2. **在控制面增加显式 Context/Run Scope。** 一个 Run/Trial scope 可以携带 `run_id`、`trial_id`、logger、event publisher 和 artifact store；插件通过 scope 获取依赖，而不是使用全局变量。Scope 应只影响控制面与观察面，不能改变 LoadEngine 的时钟和 arrival 语义。
3. **为非核心扩展引入有限事件模式。** `emit`/`parallel`/`waterfall` 的语义可映射为 run lifecycle、实时事件广播、请求编码/解码 middleware。每类事件应有固定 schema，禁止任意插件修改 canonical facts。
4. **保留可诊断的 effect tree 思路。** 为插件实例记录启动阶段、资源、停止耗时和清理错误，写入 Run manifest/artifact；这比只记录 plugin name/version 更能定位 Web、遥测和 exporter 泄漏。
5. **借鉴 loader 的配置树，而不是运行时动态替换。** Web 配置可采用可校验的 profile/group/patch；解析后生成当前项目的 frozen ComponentGraph，运行中只允许发出控制命令，不允许新增或重排核心 Slot binding。

## 7. 冲突点与明确不建议照搬的部分

1. **动态依赖激活与压测确定性冲突。** Cordis 允许服务出现/消失后自动 reload 消费者；LoadEngine 的 protocol、arrival policy、feed、observer 必须在 Trial 开始前冻结，否则同一 Trial 的 offered、latency 和错误率不可比较。
2. **事件 listener 顺序不能成为隐式指标语义。** Cordis 的 `prepend`、注册顺序和 waterfall 适合应用扩展，但压测指标必须由核心生命周期显式发布；观察插件只能追加事实，不能截断、重写或延迟 request completion。
3. **Context Proxy/隔离标签不适合热路径。** 服务解析和 traceable Proxy 有运行时开销；不要在每个 request/attempt 或 token chunk 上创建 Context。它最多用于 Run/Trial 控制面和插件初始化。
4. **Cordis 的 HMR 不应进入 measured run。** 局部重载、模块缓存清理和异步 dispose 会改变客户端 CPU、连接池和事件循环，必须限制在开发/控制面；测量阶段只接受明确的 stop/cancel。
5. **不引入“通用 Fiber”替换现有 LoadEngine。** 当前 LoadEngine 已明确拥有 clock、permit、Attempt、drain、cancellation 和确定性事件顺序；Cordis Fiber 解决的是插件资源活跃性，两者职责不同。

## 8. 建议的长期边界

```text
Bootstrap / Web Control Scope
  -> resolve plugin catalog + validate config
  -> freeze ComponentGraph + Run manifest
  -> start independent worker

Measured LoadEngine (唯一调度循环)
  -> protocol / middleware / observer slots
  -> canonical request/attempt/session facts

Post-run Control Scope
  -> telemetry import / comparison / bottleneck analysis / reports
  -> Web/TUI/HTML projections
```

结论：Cordis 能为“Everything is a Plugin”提供有价值的**生命周期、作用域、依赖可见性和可逆资源管理**思路，但不能作为当前打流内核的并发模型。最稳妥的改进是把 Cordis 风格限制在 bootstrap、Web/control、telemetry 和 post-run analysis；继续保持 `ComponentGraph` 在 Run 前冻结，并让 `LoadEngine` 保持唯一、可测量、无动态插件变更的热路径。
