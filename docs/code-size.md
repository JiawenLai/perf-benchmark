# 代码规模与核心边界

核心是所有 Plugin 必须遵守的领域、测量、执行和资源不变量的公共底座。代码规模按职责分类，
不按实现语言、是否可选、是否位于请求热路径判断。Python、Go、手写 SQL 统一统计物理行，
包括空行、注释和 docstring。第三方依赖本身不计入；仓内手写的依赖封装仍按职责分类。

## 分类

| 类别 | 内容 | 核心预算 |
| --- | --- | --- |
| core | 领域对象、生命周期、事实与契约、Registry、Coordinator、公共准备和输入流、执行与调度机制、连接/传输/计时、取消、队列、可靠结果交接、公共诊断生命周期 | 计入 |
| application | CLI 参数解析、配置文件读取、入口及版本声明；后续展示应用需明确登记 | 单独报告 |
| plugin | 显式注册的具体 Stage 实现目录 | 单独报告 |
| hook | 已登记的具体 Hook 实现 | 单独报告 |
| integration | 具体 Prometheus/OTLP 转换及独立消费程序 | 单独报告 |
| corpus | 独立离线数据集工具 | 单独报告 |

`core/pipeline/runtime` 是主要核心区域。`plugins/__init__.py` 的公共注册与 catalog 也计入核心。
HTTP、WebSocket、Go IPC 模板承载连接、测量及资源约束，均计入核心，不因具体 Executor 使用而排除。

Observation 的边界按职责拆分：`core/observation.py` 的事实与时钟、
`pipeline/contracts/observation.py` 的契约、`runtime/observation.py` 的进程与通知生命周期、
`runtime/observation_discovery.py` 的注册文件发布与清理生命周期计入核心。
`runtime/observation_export.py` 的 Prometheus/OTLP 转换和 `app/observe.py` 的消费程序、Alloy 目标格式转换属于具体集成。
混合文件按核心计入，避免逐行挑选有利范围；不为调整计数移动代码。

`app/nsight.py` 是 NVIDIA CSV 摘要到 Loki 的离线具体集成，单独计入 integration。
它不管理 Benchmark 生命周期、不计算正式指标、不读写 Run SQLite。
`deploy/gpu/capture.py` 是 GPU 端容器部署工具，独立启动诊断进程，不承载公共执行能力。
`deploy/gpu/remote.py` 只负责 SSH 认证、部署文件传输与远端部署命令，属于部署工具；
Run、Observer 和 Go worker 的生命周期仍由现有公共 Host 管理，没有搬移或复制核心能力。

## 门槛与报告

- 核心达到 8,500 行时输出 `prewarning`，超过 9,000 行测试失败。预警是规模报告，不产生 Python warning。
- 各类别和全部生产源码同时报告；相对 HEAD 的增量使用**当前分类规则重新统计 HEAD**，包含新增与删除的源码。
  没有 Git 历史时基线明确显示 `unavailable`，不将缺失基线当作零行。
- 统计调整导致的重新归类与实际代码删减分别说明。历史验证报告保留当时的统计口径和结果。
- 测试、示例、基准脚本不计入生产源码预算；Go 的 `_test.go` 同样排除。

执行 `uv run pytest tests/core/test_code_size.py -q` 查看分组报告和门槛结果。

## 新增文件与职责变化

`tests/core/test_code_size.py` 是分类与计数的可执行清单。除已注册的具体 Stage 实现目录外，
非核心文件使用带职责说明的精确路径清单；新增未分类文件和目录默认计入核心，
即使位于 app、hooks、corpus 下也不自动排除。失效或重复的排除路径使测试失败。

修改分类时说明文件的职责、公共契约和依赖方向。具体实现中出现公共生命周期或测量能力时，
应将公共能力恢复到核心统计范围；不能利用已排除的目录隐藏公共代码。
新增独立 Plugin 仍遵循显式注册规则，公共 Host/support 不随具体实现目录被排除。

## 精简原则

优先删除重复状态、重复转换和重复资源管理，复用项目已有成熟组件。不要仅为了少几行而增加转发层、
泛化框架、压缩排版、删除必要注释或弱化校验。不给单个文件设置机械的行数硬上限。

评估事实转换时保留可变领域对象与不可变测量/持久化事实的隔离。相似的冻结函数只有在输入范围、
不可变保证和错误语义一致时才能合并。Metrics/Saver 已共用 AsyncBatchWriter，不再为计数增加包装。
HTTP 的 Python/Go 模板有不同执行和解码责任，只有证明路径已无使用需求后才删除。

规模门槛通过只表示符合代码规模约束，不代表功能、性能或测量准确性验收通过。
