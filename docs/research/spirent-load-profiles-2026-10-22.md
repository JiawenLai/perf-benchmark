# 思博伦打流工具的负载曲线、容量测试与统计方法调研

调研日期：2026-10-22。范围：Spirent / VIAVI Avalanche、TestCenter，以及 RFC 2544、2889、9004。仅调研，不修改本项目调度逻辑。

## 1. 结论与证据边界

值得学习的是三个分离：**负载的控制对象与负载曲线分离；单次持续压测与多次容量搜索分离；配置目标与实际施加、实际完成分离。**“爬坡—保持—下降”在这些成熟工具中是已使用多年的模式，但这不意味着爬坡本身能证明业务真实，也不意味着网络设备的零丢包吞吐可直接作为 LLM goodput。

资料要区分两套产品：

| 产品 | 主要对象 | 负载与观察边界 |
| --- | --- | --- |
| Avalanche | L4–7 有状态应用交互、用户及连接 | 并发用户、会话产生率、TPS、CPS、并发连接等；含应用流程与 think time |
| TestCenter 的 L2/3 流量与 RFC 测试包 | 帧、端口、流和网络设备 | 帧率、字节率、线速百分比、burst；统计收发、损失、延迟等 |

依据为 [Avalanche 现行官方 datasheet 第 1–3 页](https://www.viavisolutions.com/ja-jp/node/124218) 与 [TestCenter RFC 2544 官方 datasheet 第 1–2 页](https://www.viavisolutions.com/en-us/literature/testcenter-rfc-2544-benchmarking-data-sheets-en.pdf)。这里把 TestCenter 限定在本次查到的 L2/3 功能，不能据此把整套 TestCenter 产品能力限定为 L2/3。

品牌和资料归属也有变化：[VIAVI 官方支持页](https://www.viavisolutions.com/en-uk/transferring-customers-viavi-service-and-support)确认已接收 TestCenter、Avalanche 等产品线及其支持资源。本报告引用的 VIAVI 官方资料因此是相关产品的一手来源。

证据等级：

- **现行官方公开资料**：VIAVI 官网产品页、datasheet、官方支持入口；可确认公开能力，不能确认内部调度算法。
- **厂商公开源码示例**：`Viavi-TestCenter/nfv-solutions`；可确认示例如何配置和执行 API，不代表当前闭源引擎实现。
- **历史厂商原文的外站镜像**：Avalanche 中文培训 PDF，有文档编号、修订信息和支持地址。用于说明历史已验证的阶段设计，明确不是现行版本手册；不能保证当前 UI、字段和默认值一致。
- **标准原文**：RFC Editor；用于确认方法和统计要求，不能自动推断每个产品版本完整符合全部条款。

## 2. Avalanche：先选负载轴，再编辑阶段

### 2.1 负载并不等于一个 max-concurrency

现行官方资料列出五类可选控制变量：connections/s、concurrent connections、transactions/s、new user sessions/s、concurrent users；并支持 think time 和 variable think time。[Avalanche datasheet 第 2 页](https://www.viavisolutions.com/ja-jp/node/124218)

对 LLM 的对应关系属于设计推导，不能简单改名等同：

| Avalanche 控制对象 | 对 LLM 压测的启发 | 必须保留的区别 |
| --- | --- | --- |
| concurrent users | 有限用户群按业务流程循环，包含阅读、思考、下一轮 | 用户可能正在思考，不等于 HTTP in-flight；一个 Session 可能有多个 Turn |
| new user sessions/s | 外部新会话按给定过程到达 | 一次会话可产生多个后续请求，会话率不等于请求率 |
| transactions/s | 外部事务或请求到达率 | 配置的到达率不等于真正发出率，更不等于成功完成率 |
| concurrent connections | 连接表或长连接持有规模 | HTTP keep-alive 和多路复用使连接数不等于请求并发数 |
| connections/s | 握手、连接建立的吞吐能力 | 若用每请求新建连接强行产生该负载，测到的可能主要是连接/TLS 成本 |

需要先回答“增长的是业务用户、Session、Turn 到达率，还是活动请求上限”，再定义曲线。只写“从 10 并发爬到 100 并发”不足以描述有限用户业务模型。

### 2.2 爬坡、保持、释放是明确的测试阶段

历史《Avalanche 吞吐量测试》，文档编号 `STC-L47-300-0401-03-CN`，修订页记载 2009 年 6 月，§4.12 / 文内第 10–11 页，以 Connection/s 为负载轴，设置协商、爬坡、维持、释放几个阶段。[厂商历史培训材料镜像](https://www.spirepair.com/pdf/tech_data/avalanche/STC-L47-300-0401-03-CN-Avalanche%20Max%20Http%20Throughput%20Testing.pdf)

能确认的是：这一历史产品操作流程已经把准备、增载、持续观察、卸载分开。不能从此确认当前版本每一阶段的插值函数、控制周期、欠发追赶规则、保持时间是否默认排除启动瞬态，以及下降时的强制取消策略。

对本项目可借鉴的最小语义是：

```text
prepare / settle → ramp-up → hold → ramp-down → drain
                       时间内连续保留运行状态
```

其中 ramp-down 和 drain 应是不同动作：前者降低新负载目标；后者停止新准入并等已有请求收尾。这个区分是本报告对 LLM 工具的建议，不是对 Avalanche 内部行为的断言。

### 2.3 真实业务模型还包含请求之间的关系

Avalanche 的官方公开能力包含带状态的 Web 交互与 think time。[Avalanche 官方 datasheet](https://www.viavisolutions.com/ja-jp/node/124218) 对 LLM 而言，初始同时启动大量请求只是业务不真实的一种可能原因；还应控制输入/输出长度混合、会话依赖、用户间隔、共享前缀、冷热缓存与请求到达随机性。

“慢慢爬坡”能减少起步同步到达产生的瞬态，但如果稳态请求仍高度同步、超出服务能力或者全部为长输入，仍可能持续挤压 prefill。是否发生这种情况，需要请求计时事实与服务端调度/队列/算力观测共同判断，不能仅根据 TTFT 增大断言所有请求处于某个服务端阶段。

## 3. TestCenter：流量产生、测量与测试编排分开

### 3.1 流量层的可控项

官方 pX3 datasheet列出按端口或按流速率、burst、timed、step transmission、manual scheduler 等模式；支持不中止发生器和分析器而修改速率及帧长。[厂商 pX3 datasheet](https://assets.ctfassets.net/wcxs9ap8i19s/6WzUU3tXObytE8IPDDToRp/336291c3e435eaba117a503d0d56d4cb/DS_pX3_400G_8-port_Appliance_RevV.pdf)

这提供的成熟模式是“执行机制持续存在，测试编排改变目标”，而不是每变一个负载点都重建连接、重置设备、清空所有运行状态。并非所有测试都必须连续：独立容量试验恰恰需要隔离和重新稳定，两者用途不同。

### 3.2 测试层的控制项

官方 RFC 2544 包把 stagger start、traffic start delay、delay after transmission、按秒或按帧 burst 的持续时间列为测试控制项；学习参数单独管理 L2/L3 learning、速率、重试和验证。[TestCenter RFC 2544 datasheet 第 2 页](https://www.viavisolutions.com/en-us/literature/testcenter-rfc-2544-benchmarking-data-sheets-en.pdf)

启发是把初始化/预热、实际施压、等待残留结果分开；但不能把这些网络参数直接作为 LLM 稳态排除窗口，也不能把 stagger start 一项等同于完整的线性并发 ramp。

### 3.3 公开自动化例子如何实现容量搜索

官方仓库的历史 Python 示例通过 `Rfc2544SetupThroughputTestCommand` 把 `Duration`、`NumOfTrials`、`AcceptableFrameLoss`、`RateInitial`、上下界、步长、分辨率和 `SearchMode` 传给 TestCenter；随后运行 sequencer，等完成，再从结果数据库的详细汇总视图导出。命令行的搜索模式是 BINARY、STEP、COMBO。[源码固定提交 `94f56aa4`，2015-10-16](https://github.com/Viavi-TestCenter/nfv-solutions/blob/94f56aa40b5a614265021c03b3443e5d12feba19/testcenter-rfc2544-throughput.py)

这是“试验编排调用底层公共发生器/分析器”的可见实现，而非 Python 示例自己逐包实现测量。该代码历史较久，且不能查看产品闭源搜索内部，因此不据此声称当前引擎如何二分、如何处置非单调结果或如何分配硬件任务。

对本项目的推导：阶段曲线是一个 Trial 内的时间函数；capacity search 是多个有独立结果和判定的 Trial。后者必须记录每次试验和搜索边界，不能只留下最后一个成功点，更不能只以 HTTP 成功或峰值 TPS 判定 LLM 容量。

## 4. 网络打流怎样统计，哪些原则可以移植

### 4.1 同时保留目标、实际施加与实际产出

RFC 2889 附录 B 明确区分 Intended Load 与 Offered Load；设备施加拥塞控制时，两者可能不同。§5.5.4 还要求报告实际 offered load 和对应 forwarding rate。[RFC 2889](https://www.rfc-editor.org/rfc/rfc2889.html#appendix-B)

迁移到 LLM 时至少区分下面的事实，名称应服从本项目契约，不直接把标准名强贴到不同语义上：

```text
配置的目标曲线
→ 计划到达
→ 客户端准入 / 等待 / 拒绝
→ 实际发送
→ 服务端返回 / 客户端超时或取消
→ 成功完成且满足 SLO
```

如果客户端达到并发上限后把原本的外部到达压住，成功吞吐可能看似稳定，但负载模型已经改变。必须能显示目标与实际施加的差额、调度迟到、积压、拒绝/未准入；客户端未发出的请求不能伪造为服务端失败。

### 4.2 事实按流/端口分组，速率与累计量并存

TestCenter 官方 pX3 资料同时列出逐流、逐端口的 Tx/Rx 帧计数与速率、字节计数与速率、错误，以及逐流延迟统计；signature 包含序列号和时间戳。[pX3 datasheet](https://assets.ctfassets.net/wcxs9ap8i19s/6WzUU3tXObytE8IPDDToRp/336291c3e435eaba117a503d0d56d4cb/DS_pX3_400G_8-port_Appliance_RevV.pdf)

LLM 的对应建议是保留请求事实，按负载阶段、模型/任务、输入输出长度、会话/请求类别派生视图。网络帧延迟与 TTFT/ITL 的边界不同，硬件时间戳精度也不能作为软件 HTTP 客户端的精度承诺。SSE event 不是 token，不能借鉴网络逐帧计数就按 chunk 数计算 token throughput。

### 4.3 每个试验有阶段，容量结论需要稳定持续与重复

RFC 2544 §23 的单次试验含学习/稳定、正式发送、等待残留帧和再稳定；§24 建议正式试验至少 60 秒，搜索可以用较短试验，但最终确定应使用完整长度；§26.1 用无丢包的最大输入率定义该项 throughput。[RFC 2544](https://www.rfc-editor.org/rfc/rfc2544.html#section-23)

这些数字服务于网络设备基准，并非 LLM 通用时间推荐。本项目应依据请求持续时间、自动扩缩容、缓存、KV 状态、尾部样本量及业务 SLO 确定 ramp、settle、hold 和重复方案。保持 60 秒不自动证明已稳态；反过来，通过人为丢掉一个“很差的启动阶段”也不能修饰端到端业务结论。

建议同时交付：全程事实、预先定义的 hold 窗口、hold 内的时序变化与样本量、drain 结果。若判定“已稳定”，应报告可复现条件；不把一个标为 hold 的时间段自动命名为 statistically steady。

### 4.4 阶段边界不能靠简单按完成时间过滤

这是 LLM 场景的设计推导，未在所查 Avalanche 公开资料确认其内部采用相同方式：

- **请求体验队列**：按发送或准入时间选择某阶段开始的请求，后续完成即使进入 drain 仍回归原队列。这样避免只统计快请求、漏掉边界处慢请求。
- **时间窗口产出**：统计某窗口内实际产生的完成数或输出 token，分母是这个完整窗口时长；不能拿最终整条请求 token 总数倒灌至其发起窗口。
- **占用情况**：活动请求、等待请求等应计算窗口内时间加权占用，并保留开始/结束值与趋势，不能只用几个快照均值。
- **未完成请求**：明确 pending、active、失败、取消、drain 超时；SLO 通过率不能只用成功完成者作分母。

两套窗口回答的问题不同，应并列展示并写清归属。不能在客户端不具备可靠逐 token 观测时估算出“实际 token 窗口吞吐”后当作实测。

## 5. 三份 RFC 各自解决什么问题

| 方法 | 主要目的 | 对本项目的启发 | 不能直接照搬 |
| --- | --- | --- | --- |
| RFC 2544 | 网络互联设备 throughput、latency、frame loss、back-to-back 等基准 | 定义固定条件、多个试验、持续时间、收尾和报告 | 零丢包吞吐不等于 LLM SLO goodput；帧长不等于 token 长度 |
| RFC 2889 | LAN switching 的拓扑、拥塞控制、转发率、地址处理等 | Intended/Offered/Forwarding 区分；不同拓扑和背景流量分别评价 | 并发 HTTP 请求没有 MAC 地址学习等同过程 |
| RFC 9004 | 更新 RFC 2544 §26.4 的 back-to-back burst 方法及结果解释 | 突发容量与持续能力分别测；每次独立搜索与重复结果保留 | 不是通用 ramp 规范，也不是新版全部 RFC 2544 |

标准依据：[RFC 2544](https://www.rfc-editor.org/rfc/rfc2544.html)、[RFC 2889 §1](https://www.rfc-editor.org/rfc/rfc2889.html#section-1)、[RFC 9004 摘要及 §6–7](https://www.rfc-editor.org/rfc/rfc9004.html)。RFC 9004 要求对多次独立 back-to-back 测试报告平均、最小、最大、标准差，并保留重复次数和搜索参数；其作用范围不是所有吞吐测试。

## 6. 可移植到本项目的设计方向

以下是建议，不是已实现能力判断；本项目现状由主调研报告结合当前源码确定。

1. **先完成一种完整曲线**：同一 Trial 内显式 ramp-up + hold + stop/drain；控制对象必须有明确定义。不要先造通用脚本语言、配置 DSL 或自适应框架。
2. **随后完整补齐第二种控制模型**：到达率曲线与并发/用户曲线分别有清晰语义，`max_concurrency` 是资源上限还是目标不得混用。限制触发后的等待、拒绝和停止都须可观测。
3. **曲线是计划，阶段是统计维度**：保持现有 Run → Trial → Session → Turn，不为阶段增加领域层级；预先定义阶段边界和归属，并记录运行时实际边界。
4. **动态限额应平滑改变准入**：下降时优先减少新请求，不因目标降到 10 而立即取消已有 20 个活动请求。业务强制 abort 若有需求，应有独立明确语义。
5. **容量搜索复用单次试验**：固定 SLO、负载组合、hold、drain、重复次数和步长，再进行试验搜索。记录所有失败点、非单调性与不确定区间，不反复跑到最好结果当容量。
6. **统计走可靠请求事实**：Hook/可视化只观察；SQLite/ResultReader 派生阶段报告，不能由一个诊断页面自行拼另一套 TTFT/吞吐公式。

合理验收必须包括：目标与实际施加曲线是否一致，是否有起步 burst，hold 是否完整持续，下降时是否产生误取消，跨阶段请求是否被漏计，积压是否随时间增长，以及相同负载下客户端 CPU/RSS 与尾延迟是否增加。纯调研不运行生产压测，也不能把这些建议写成已验收。

## 7. 本次未确认的部分

- Avalanche 当前版本 phase editor 的精确字段、默认曲线、插值与调度周期。
- Avalanche 的稳态统计是否自动排除 ramp，以及跨阶段完成请求采用何种归属规则。
- 各负载轴控制欠发、积压、反馈误差、优雅下降时的内部算法。
- TestCenter 当前闭源容量搜索的所有细节，及每个具体硬件型号/授权包是否支持同一能力。
- 网络工具的宣称性能不构成对本项目 LLM 压测性能的证据。

这些不确定性不妨碍借鉴“控制量、曲线、统计窗口、容量搜索分离”的模式；但若要复刻某个具体版本，应进一步取得该版本官方用户/API 手册和可重复运行的设备配置。
