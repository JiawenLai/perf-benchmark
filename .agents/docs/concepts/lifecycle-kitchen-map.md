# 生命周期口语对照

> Agent 内部教学材料。领域词以 `.agents/domain/CONTEXT.md` 为准；本表只把厨房口语映射过去，不引入新概念。

| 口语 | 领域词 | 所有者 | 不是 |
|---|---|---|---|
| 买菜 | Dataset Loading（物理读）+ 已解析 Tokenizer | Chassis Module；tokenizer 是 resolved resource | Load Execution、`run_trial` |
| 备菜 | Workload Preparation：Dataset Load/Normalization → Selection/Materialization | Chassis + 显式 Profile | protocol wire body、Attempt |
| 炒菜 | Load Execution：`LoadEngine.run_trial` 调度 Session/Turn，执行 Attempt，写 Host Event → SQLite | Chassis Runtime；Protocol Plugin 此时编码 wire body | Chunk 调度、结果公式 |
| 吃 | Result Processing：Result Projection → console / html / xlsx / sink | 只读 Persisted Run Facts | 把 SQLite 当 metrics-db、从 Online Observation 出正式数字 |

Session / Turn 是 Runtime 调度单位。Output Chunk 是协议解码出的观察单元，只用于观察或取消。

Web、TUI、headless 都是 Run Host 适配器，共用同一条 Run Control 和 `BenchmarkDefinition.compile`。TUI 不拥有第二套调度器或编译器。
