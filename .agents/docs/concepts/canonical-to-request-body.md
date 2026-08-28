# CanonicalWorkloadRecord → Request Body

> 从 Profile 归一化后的统一记录，到真正 HTTP `json_body` / `multipart_body` 之前的数据流。  
> 重点：每个类型/阶段的**作用**、**角色**、**为什么要这样**；以及**底座模块 vs Plugin** 谁处理、产物是什么。  
> 代码权威：`datasets/preparation/`、`application/preparation/selection_assembly.py`、`application/preparation/workload_feed.py`、`application/preparation/canonical_protocol.py`、`plugins/protocol/`.
> 图（模块归属 + 产物）：本地 `archify/canonical-to-request-body.html`（生成图，不入库）。

## 1. 命名澄清

仓库里**没有**名为 `WorkloadRecord` 的类型。统一记录名是 **`CanonicalWorkloadRecord`**。

| | |
|--|--|
| **作用** | 把任意源数据集形状收敛成一种协议无关、可落盘、可选型的内部事实 |
| **角色** | Dataset Profile 之后、Protocol 编码之前的**唯一记录边界** |
| **为什么** | 若每种数据集 / 每种协议各保留一套内部结构，Loader、选型、调度、编码会互相耦合；统一记录后，换数据集只换 Profile，换协议只换 Encoder |

---

## 2. 总览：为什么要拆这么多层

目标不是“多几个 dataclass”，而是把四件不同职责拆开：

1. **语料事实是什么**（Canonical）——与 HTTP 无关  
2. **压测要发哪些、按什么视图发**（Candidate / Sequence）——与协议字段无关  
3. **这一次 Attempt 的运行时身份是什么**（RequestSpec）——与 wire format 无关  
4. **对端 API 要什么 JSON / multipart**（HttpRequest）——只在最后一跳出现  

这样：数据集适配、工作负载选型、压测调度、协议差异可以独立演进；内存与媒体也能分阶段控（准备期预算 vs 运行期 prefetch）。

主路径：

```text
raw batch → CanonicalWorkloadRecord → prepared parquet
         → WorkloadCandidate → RequestTemplate / ExecutionSequence
         → (media localize → feed prefetch)
         → RequestSpec → Protocol Encoder → HttpRequest body
```

---

## 3. 各类型：作用 / 角色 / 为什么

### 3.1 `CanonicalWorkloadRecord`

定义：`perf_benchmark/datasets/preparation/__init__.py`

| | |
|--|--|
| **作用** | 承载一条“源请求”的全部压测相关事实：要发给模型的输入、身份键、历史时间/用量/响应、可选控制项 |
| **角色** | **语料层真相**。Profile 的输出；Construction / Selection / Protocol 校验的输入。不再保留源 JSON 形状 |
| **为什么** | Profile 只做“形状适配”，不做“某个 OpenAI body 长什么样”。下游若直接吃 raw JSON，每换一个数据集就要改协议与调度 |

**字段分组（为什么这样分）：**

| 分组 | 字段 | 作用 | 为什么单独留 |
|------|------|------|----------------|
| 载荷 | `model_input`, `input_kind` | 真正要驱动模型的内容与种类 | body 最终只从这里（经 Protocol）派生；与 wire schema 解耦 |
| 身份 | `source_request_id`, `request_projection_id`, `user_key`, `conversation_key`, `session_key`, `turn_ordinal`, `source_order` | 去重、投影、Session 聚合、稳定排序 | Request 视图 vs Session 视图靠这些键，而不是靠文件名或协议字段 |
| 历史 | `source_created_at/at`, `historical_usage`, `historical_response`, `tool_calls` | 回放、资格、分析、对比 | **不自动进 body**；历史响应是观测事实，不是当前请求载荷 |
| 准备/限制 | `prepared_input_token_count`, `requested_output_limit` | 选型估算、输出上限 | 准备期可算 token；运行期变成 `max_output_tokens` |
| 扩展 | `metadata`, `generated_session` | profile 名、`request_controls`、生成标记等 | 让协议能力校验与诊断有处可挂，又不污染 `model_input` |

---

### 3.2 `PreparedDatasetRef` / Prepared parquet

| | |
|--|--|
| **作用** | 把流式产出的 Canonical 记录**持久化**成可复用制品（`canonical_records.parquet` + 元数据） |
| **角色** | 准备阶段与运行/选型阶段之间的**缓存边界** |
| **为什么** | Canonical 生成可能很贵（大目录、Hub、normalize）；落盘后同一语料可反复选型/压测，且 Construction 可用 DuckDB 按键查询，而不把全量 Python 对象常驻内存 |

---

### 3.3 `WorkloadCandidate`

定义：`construction.py`

| | |
|--|--|
| **作用** | 声明“一个可被选中的工作负载单元”由哪些 `source_request_id` 组成 |
| **角色** | **选型输入**。还不是可发送请求，只是成员关系 + 视图身份 |
| **为什么** | 独立请求压测（1 记录 = 1 候选）与多轮 Session 压测（多记录 = 1 候选）是不同粒度。先构造候选，再 materialize，避免在选型阶段就展开完整消息与媒体 |

- Request 视图：按 `request_projection_id` 聚（通常 1 turn）  
- Session 视图：按 `session_key` + `turn_ordinal` 聚（多 turn）

---

### 3.4 `RequestTemplate`

定义：`core/models.py`

| | |
|--|--|
| **作用** | 描述“这一轮如果发送，内容与限制是什么”——仍协议无关 |
| **角色** | Canonical 到运行时之间的**可执行请求模板**（挂在 `Turn` 上） |
| **为什么** | Canonical 还带着历史响应、rejection 无关字段、构造键等；模板只保留发送所需：`source_request_id` + `input` + token 上下限 + 必要 metadata。这样 Feed / Engine 不必理解 Profile |

由 `canonical_request(record)` 生成：`MediaLocator` → `MediaReference`（此时通常仍无 `payload`）。

---

### 3.5 `Turn` / `ExecutionSequence`（`WorkloadUnit`）

| | |
|--|--|
| **作用** | 把一个候选展开成有序轮次：每轮一个 `RequestTemplate` |
| **角色** | **调度单元**。独立请求是 1-turn sequence；Session 是多-turn sequence |
| **为什么** | 引擎按“序列 + 轮次”推进（含 think time、session 状态），不能直接按 parquet 行调度。Sequence 固定了顺序与身份，运行时只消费 turns |

---

### 3.6 `PreparedWorkload`（artifact 句柄）

| | |
|--|--|
| **作用** | 指向选型物化结果：`units` / `turns` / `media/` 等制品 |
| **角色** | Trial 运行前的**工作负载快照** |
| **为什么** | 选型结果必须可复现、可校验（identity / hash）；运行期 Feed 只读制品，不再回头扫整个 canonical 语料 |

（注意：`construction.py` 里另有一个同名内存结构 `PreparedWorkload(units, candidates)`，那是物化过程的中间结果；对外句柄在 `core/models.py`。）

---

### 3.7 `RequestSpec`

定义：`core/runtime.py`

| | |
|--|--|
| **作用** | 描述**这一次 Attempt**要发什么：run/trial/request/attempt 身份 + `input` + 上限 + 元数据 |
| **角色** | Engine 与 Protocol Encoder 之间的**运行时契约** |
| **为什么** | 同一条 `RequestTemplate` 可能重试多次（多 Attempt）。每次 Attempt 需要独立 `attempt_id` / 序数，但不能改语料模板。Spec = 模板载荷 + 本次运行身份 |

`encode_canonical_record` / `AttemptLifecycle.make_spec` 负责组装；Encoder 只认 Spec，不直接读 parquet。

---

### 3.8 `HttpRequest`

定义：`protocols/http.py`

| | |
|--|--|
| **作用** | 真正可发给传输层的 HTTP 请求：`url` + `headers` + **恰好一个** `json_body` 或 `multipart_body` |
| **角色** | **线格式边界**。此前一切都是领域对象；从此才是 HTTP |
| **为什么** | 协议差异（chat completions vs responses vs embeddings vs multipart audio）只应出现在最后一跳。提前拼 JSON 会让选型/调度绑死某一 API |

例：`OpenAIChatEncoder.encode` 把 `spec.input.messages` 编成 OpenAI `messages`，加上 `model` / `stream` 等 **target 配置**，再交给 middleware 补 Authorization 等 headers。

---

## 4. 各阶段：作用 / 角色 / 为什么

### 4.1 Profile 归一化 → Canonical

| | |
|--|--|
| **作用** | 把 Loader 的 raw 行变成 `CanonicalWorkloadRecord` |
| **角色** | 数据集形状适配的**唯一出口** |
| **为什么** | IO 格式（json/parquet/HF）与字段形状（gsm8k/swe/…）正交；Loader 不理解业务字段，Profile 不理解物理格式 |

### 4.2 发布 prepared parquet

| | |
|--|--|
| **作用** | 流式写入 Canonical，形成可查询制品 |
| **角色** | 准备完成的**冻结语料** |
| **为什么** | 与“边加载边发请求”解耦：先保证语料合法可复现，再选型；也便于内存分批（Loader `memory_budget_mb`） |

### 4.3 Workload 构造（Candidate）

| | |
|--|--|
| **作用** | 按工作负载视图把记录聚成候选集合 |
| **角色** | Selection 的候选空间 |
| **为什么** | “有哪些可测单元”应先于“选出哪些、编成什么协议”。否则 Session 多轮与独立请求无法共用同一套选型插件 |

### 4.4 选型物化（Template + Sequence + media localize）

| | |
|--|--|
| **作用** | 把选中候选变成可调度 Sequence，并把媒体落到 prepared 目录、改写 URI |
| **角色** | 从语料到可运行制品的**编译** |
| **为什么** | localize 只做盘上拷贝：准备期可并行/可失败重试，且制品自包含。此时不塞 `payload`，避免选型阶段内存爆炸 |

### 4.5 运行时 Feed 预取

| | |
|--|--|
| **作用** | 按调度需要读取 turns，并把媒体字节装入 `MediaReference.payload` |
| **角色** | Engine 前的**有界预取窗口**（`prefetch_units` / `prefetch_mb`） |
| **为什么** | 编码若在目标事件循环里读盘/读网，会拖垮压测客户端自身。预取把 IO 放在供给侧，并用独立预算限制热数据量（与 Loader 预算分开） |

### 4.6 Attempt → Spec → Encode → Body

| | |
|--|--|
| **作用** | 为每次 Attempt 生成 Spec，再由 Protocol Plugin 编成 `HttpRequest` |
| **角色** | 协议适配的**唯一入口** |
| **为什么** | 重试、限流、多 API key、stream 开关属于运行/目标配置，不属于语料。Encoder 缺媒体 payload 时直接失败，防止“看起来在压对端，实际在压自己的磁盘” |

---

## 5. 过了哪些底座模块 / Plugin？谁处理？产物是什么？

编排入口是底座 **`application.workload_preparer`**（`WorkloadPreparer`）：串起 Dataset 准备、Selection、Prepared Workload、Trial 装配；**不**自己解码协议 body。

### 5.1 一览表（按流水线顺序）

| 步骤 | 类型 | 谁处理（代码位置） | Plugin？ | 产物 |
|------|------|-------------------|----------|------|
| 1. 物理加载 | **底座模块** + **Loader Plugin** | 底座 `datasets.preparation.loaders`（`LoaderCatalog` 自动分派）；实现在 `plugins/loader/<format\|hub>/` | 是（**非 Activation**：用户不配） | `ProfileInputBatch`（raw Arrow 行，内存流） |
| 2. 形状归一化 | **Chassis Profile**（由 Dataset Plugin 身份绑定） | Activation 选 `gsm8k-dataset` 等 → 编译 `DatasetConfig`；**执行** Normalizer 在 `datasets.preparation.profiles` | 是（**Activation** 选形状；归一化代码在 Chassis） | `CanonicalWorkloadRecord` 流 |
| 3. 发布语料制品 | **底座模块** | `datasets.preparation`：`DatasetPreparer` + `PreparedDatasetStore` | 否 | **`PreparedDatasetRef`** → `canonical_records.parquet` + metadata（磁盘） |
| 4. 工作负载视图构造 | **底座模块** | `datasets.preparation.construction`：`WorkloadConstruction` / `WorkloadConstructor` | 否 | 查询态 **`WorkloadCandidate`**（通常不单独落盘） |
| 5. Selection 策略 | **Selection Plugin** | `plugins/selection/default` 编译出 `SelectionCompilation`（配额/排序/token 范围等） | 是（Activation） | **策略对象**（配置编译结果），不是数据文件 |
| 6. 执行 Selection + 物化 | **底座模块** | `application.selection_assembly`：按策略在 DuckDB 上选候选，再 `materialize` | 否（执行在底座；策略来自 Plugin） | 临时 selection 关系 → **`PreparedWorkload` artifact**（`units.parquet` + `turns.arrow` + `media/`） |
| 7. Workload 调度形态 | **Workload Plugin**（编译）+ **Chassis engine**（执行） | `plugins/workload/*` 编译 Trial/调度参数；`engine` 解释并调度 | 是（Activation 编译；循环在底座） | **`FrozenWorkloadCompilation`**（如何发、并发/速率/Session 规则）；**不**产 HTTP body |
| 8. Protocol 能力/目标 | **Protocol Plugin** | `plugins/protocol/<id>/`：能力声明、Target、Encoder/Client | 是（Activation） | 选型期：能力校验；运行期：Encoder |
| 9. 运行时有界供给 | **底座模块** | `application.workload_feed`：`ParquetWorkloadFeed` + prefetch | 否 | 内存中的 `RequestTemplate`（媒体已 `payload`） |
| 10. Attempt / Spec | **底座模块** | `engine`（`AttemptLifecycle`）+ `application.canonical_protocol` | 否 | **`RequestSpec`** |
| 11. 编成 HTTP | **Protocol Plugin** + **底座传输** | Plugin `Encoder.encode` → `HttpRequest`；底座 `protocols/` 发传输、补 middleware headers | Encoder 是 Plugin；传输是底座 | **`HttpRequest`**（`json_body` / `multipart_body`） |

### 5.2 Selection：Plugin 与底座怎么分工？

| | Selection Plugin | 底座 `selection_assembly` |
|--|------------------|---------------------------|
| **做什么** | 编译「选谁」的**策略**（eligibility、quota、order、token 窗） | **执行**策略：查 prepared parquet、冻结选中身份、物化 Prepared Workload |
| **产物** | `SelectionCompilation` / `SelectionConfigModel` | Prepared Workload 制品 + Selection 元数据（id / hash / count）；**没有**长期 `selection/items.parquet` 对外制品 |
| **为什么** | 策略可替换；查询与落盘算法固定在底座，保证可复现与同一 `ExecutionSequence` 形状 |

### 5.3 Protocol：Plugin 与底座怎么分工？

| | Protocol Plugin | 底座 |
|--|-----------------|------|
| **做什么** | 声明支持的 `input_kinds` / controls；提供 `encode(spec, target)` | `canonical_protocol` 做兼容校验；`protocols/` 管 HTTP/SSE 传输与 middleware |
| **产物** | `HttpRequest` body 语义（messages/model/stream…） | 发出去的字节流、响应解码事件 |
| **何时介入** | 选型物化时可 `validate_protocol_record`；**真正拼 body 在发请求前** | Feed / Engine 之后 |

### 5.4 磁盘上稳定产物（相对运行时对象）

| 产物 | 由谁写出 | 内容 |
|------|----------|------|
| Prepared Dataset | 底座 `PreparedDatasetStore` | Canonical 全量语料 parquet |
| Prepared Workload | 底座 `selection_assembly` + staging | 选中序列的 units/turns + 本地化 media |
| （无）Selection 持久库 | — | Selection 是阶段与身份，不是独立长期数据集 |
| HttpRequest | 不落盘 | 每次 Attempt 由 Protocol Encoder 现算 |

### 5.5 一句话对照

- **Dataset Plugin**：显式选形状（编译 `DatasetConfig`）；**Chassis Profile Normalizer**：raw → Canonical  
- **Loader Plugin**：path → raw（自动）  
- **Selection Plugin**：怎么选；**底座 Selection 模块**：真的选并物化  
- **Workload Plugin**：编译调度形态；**底座 engine**：按计划发  
- **Protocol Plugin**：怎么编 body；**底座 protocols**：怎么传  
- **Engine**：何时发下一次 Attempt  

---

## 6. 与上一层边界（对照）

| 层 | 作用 | 角色 | 为什么分开 |
|----|------|------|------------|
| Loader Plugin | 物理解码 | 自动分派的 IO 适配器 | 用户不应为 `.json` vs `.parquet` 配 Activation |
| Dataset Plugin + Chassis Profile | 身份绑定；Chassis 字段 → Canonical | 显式形状适配 | 换数据集换 Plugin 身份，不改引擎 |
| Selection Plugin + 底座 assembly | 策略 + 执行选型/物化 | 决定测哪些序列 | 策略可插拔，执行算法固定 |
| Workload Plugin + 底座 engine | 调度形态编译 + Trial 循环 | 决定怎么发 | 与语料形状、协议字段解耦 |
| Protocol Plugin + 底座 transport | 编码 + 传输 | 决定 wire format 与收发 | 换 API 只换 Encoder |

---

## 7. 审阅要点

1. **唯一记录形状**：只有 `CanonicalWorkloadRecord`；没有第二套 `WorkloadRecord`。  
2. **拆层原因**：语料事实 / 选型粒度 / Attempt 身份 / HTTP 线格式是四件不同变化轴。  
3. **body 来源**：`model_input` + Protocol target；`historical_response` / usage 不自动进 body。  
4. **媒体三步**：localize（盘）→ prefetch（内存）→ encode（base64/multipart）。  
5. **两套内存预算**：准备期 `memory_budget_mb`（Loader/normalize）；运行期 `prefetch_*`（Feed）。  
6. **Selection / Protocol 都是「Plugin 定策略或编码，底座做执行骨架」**，不是整段逻辑都在 Plugin 里。
