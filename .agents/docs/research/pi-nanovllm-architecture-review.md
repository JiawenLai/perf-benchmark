# pi / nano-vllm 架构对照与 perf-benchmark 落点

## 结论

三个项目的共同骨架应当是：Host/Engine 固定主生命周期，可变能力从一个小 seam 接入，调度只做决策，
状态由少数核心数据结构承载，UI 和遥测只消费公开数据。当前最值得改的不是增加更多 Plugin 家族或
调度层，而是消除同一对象跨阶段变义。

## pi 值得采用的模式

pi 的目录先按可独立发布的能力分包：`packages/tui` 提供通用终端组件，`packages/agent` 提供 agent
循环，`packages/coding-agent` 负责产品装配。产品包内的 `core/extensions/{types,loader,runner}.ts`
分别负责插件作者接口、发现/加载、生命周期执行。扩展只导出一个工厂，工厂接收 Host 提供的
`ExtensionAPI`；工具、命令、事件和 TUI 贡献都注册到 Host，不直接拿产品内部对象。

可采用：

- 发现、Activation、运行时 provider 是三个阶段，不复用一个变义字段。
- TUI 通过 manifest/Host contribution 读插件能力，不 `isinstance` 插件实现。
- 独立插件由 entry point/包提供；内置插件走同一发现路径，没有特殊运行时权限。

不采用：热重载、权限沙箱、通用事件拦截和动态 UI 插件。Benchmark 当前只需启动时发现和冻结。

## nano-vllm 值得采用的模式

`LLMEngine` 的 `step()` 只串起 `Scheduler.schedule -> ModelRunner.run -> Scheduler.postprocess`。
`Scheduler` 决定本轮跑谁和多少 token，`Sequence` 保存一个请求的位置与状态，`BlockManager` 管
KV 物理资源。每个类型都直接表达一个事实，没有通用控制器容器。

映射到 perf-benchmark：

| nano-vllm | perf-benchmark | 责任 |
| --- | --- | --- |
| `LLMEngine` | `LoadEngine` | 唯一 Trial 主循环和生命周期编排 |
| `Scheduler` | `SchedulingResolution` + policy | 选择 arrival/admission/ready/think/context/error 决策 |
| `Sequence` | `TrialRuntimeState` / Session state | 保存请求、Attempt、Session 的当前位置 |
| `ModelRunner` | `RuntimeAdapter` / Protocol provider | 执行一次已决定的请求 |
| throughput postfix | Engine events + TelemetryCollector | 观测执行，不反向修改调度状态 |

可采用：调度私有 policy 使用 `PolicyBinding`，不要伪装成 Plugin；Engine 日志只记录 Trial 开始、
终止、失败与有界汇总；遥测在独立队列采样和下沉。

## 当前目录规则

```text
perf_benchmark/
  core/                    无 I/O 的领域事实与 Runtime DTO
  config/                  Definition 与严格配置编译
  plugins/
    catalog.py             Descriptor / Activation / Binding + 启动发现
    contracts.py           Chassis 拥有的 typed Host Contracts
    <family>/<identity>/   一能力一包；不能 import 另一具体 Plugin
  engine/
    load_engine.py         唯一 Trial 循环
    policy_binding.py      scheduler 私有 policy 身份
    workload_resolution.py workload -> 私有 policies
    runtime_state.py       请求/Session 状态
    events.py              Engine 事件发布
  application/             唯一 composition root 与阶段编排
  tui/                     Textual Run Host；只读 Catalog manifest/Run Host
  protocols/               Transport Runtime
  results/                 SQLite 事实、投影和交付
```

命名规则：安装态用 `PluginDescriptor`，用户选择用 `PluginActivation`，运行态用
`PluginBinding`，调度私有项用 `PolicyBinding`，不再用泛化的 `factory` 指代运行时对象。

## 已落地改进

- 删除 `Catalog.create_provider`，改为 `Catalog.bind`，返回不可变 `PluginBinding`。
- 删除 `PluginActivation.factory`；provider 不再覆盖 Plugin factory。
- runtime `PluginGraph` 只保存 `PluginBinding`，直接访问 `binding.provider`。
- scheduler 私有策略从 `PluginActivation` 分离为 `PolicyBinding`。
- Dataset Plugin 把 `profile/source_backed` 写入 manifest；TUI 不再 import Dataset Plugin 基类。
- Plugin bind、Trial Engine、Telemetry window 增加无敏感内容的关键生命周期日志。

