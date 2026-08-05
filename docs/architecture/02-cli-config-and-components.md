# CLI、配置与组件冻结

## CLI 入口与命令分发

```mermaid
flowchart TD
    SHELL["perf-benchmark / python -m perf_benchmark"] --> ENTRY["console_main"]
    ENTRY --> LOG_ARGS["先解析 log-file / rotation 参数"]
    LOG_ARGS --> LOGGING{"配置文件日志?"}
    LOGGING -->|是| ROTATE["RotatingFileHandler + console"]
    LOGGING -->|否| PARSER["cli.runtime.main"]
    ROTATE --> PARSER
    PARSER --> ARGS["build_parser + parse_args"]
    ARGS --> COMMAND{"command"}
    COMMAND -->|schema| SCHEMA["export_schema / write_schema"]
    COMMAND -->|run / validate| CONFIG["load_effective_config"]
    COMMAND -->|export / stats / sync-remote / reproject| CANONICAL["冻结 registry -> command handler"]
    COMMAND -->|dataset tools| DATA_TOOL["run_dataset_tool"]
    CONFIG --> RUN_OR_VALIDATE{"validate?"}
    RUN_OR_VALIDATE -->|是| GRAPH["build_component_graph<br/>只校验，不准备数据"]
    RUN_OR_VALIDATE -->|否| CONSOLE["run_with_console -> asyncio.run"]
    CONSOLE --> APP["run_benchmark"]
```

## 配置合并优先级

```mermaid
flowchart TD
    BASE{"提供 --config?"}
    BASE -->|是| TOML["读取 TOML<br/>base = 配置文件目录"]
    BASE -->|否| EMPTY["空字典<br/>base = cwd"]
    TOML --> SET["按命令行顺序应用 --set path=value"]
    EMPTY --> DEFAULT["仅 direct CLI 模式补 adapter 默认"]
    DEFAULT --> SET
    SET --> DIRECT["按路径深度应用 direct CLI / metadata"]
    DIRECT --> PATHS["相对 path 解析到 base"]
    PATHS --> PYDANTIC["EffectiveConfig.model_validate"]
    PYDANTIC -->|成功| EFFECTIVE["严格、类型化 EffectiveConfig"]
    PYDANTIC -->|未知字段 / 类型 / 跨字段冲突| ERROR["ValueError / validation error<br/>CLI exit 2"]
```

最终优先级为 `direct CLI > --set > TOML > Pydantic model default`。无 TOML 时补充的 direct CLI 默认
不改变 TOML 配置语义。

## ComponentGraph 解析与冻结

```mermaid
flowchart TD
    CONFIG2["EffectiveConfig"] --> BUILTINS["load_builtin_plugins"]
    BUILTINS --> DATA_PLAN["resolve_dataset_assembly_plan"]
    CONFIG2 --> CAPABILITY["校验 adapter output kind<br/>兼容 protocol input kind"]
    CONFIG2 --> STREAM["校验 streaming capability"]
    DATA_PLAN --> BINDINGS["按 slot 追加 binding"]
    CAPABILITY --> BINDINGS
    STREAM --> BINDINGS
    BINDINGS --> SLOTS["dataset reader / adapter / transforms / builder<br/>selectors / orderer<br/>trial / warmup<br/>arrival / admission / Session policies<br/>protocol / middleware / observer<br/>reporter / exporter / result sink"]
    SLOTS --> ORDER["重编号为连续全局 order"]
    ORDER --> CARDINALITY["校验每个 slot min/max"]
    CARDINALITY --> FREEZE["ComponentGraph<br/>tuple + MappingProxyType"]
    FREEZE --> HASH["canonical manifest -> SHA-256"]
    BUILTINS --> REGISTRY_FREEZE["freeze_plugin_registries"]
    REGISTRY_FREEZE --> IMMUTABLE["之后 register 显式失败"]
```

## preparation graph 与 final graph

```mermaid
sequenceDiagram
    participant APP as run_benchmark
    participant TOKEN as Tokenizer resolver
    participant GRAPH as ComponentGraph builder
    participant DATA as Dataset pipeline
    participant MODEL as Model preflight

    APP->>TOKEN: resolve tokenizer when model identity is known
    alt tokenizer=auto and target.model empty
        TOKEN-->>APP: defer tokenizer
        APP->>GRAPH: build preparation graph without tokenizer binding
    else tokenizer resolved
        TOKEN-->>APP: exact local or pinned remote identity
        APP->>GRAPH: build preparation graph
    end
    APP->>DATA: prepare using frozen dataset bindings
    DATA-->>APP: PreparedDataset
    APP->>MODEL: preflight target model
    MODEL-->>APP: authoritative model identity
    APP->>TOKEN: resolve deferred tokenizer
    APP->>GRAPH: rebuild final graph with final model/tokenizer identity
    GRAPH-->>APP: frozen runtime ComponentGraph + hash
```

## CLI 退出码

```mermaid
flowchart TD
    END["command finished"] --> INTERRUPT{"KeyboardInterrupt?"}
    INTERRUPT -->|是| C130["130"]
    INTERRUPT -->|否| INVALID{"ValueError / invalid config?"}
    INVALID -->|是| C2["2"]
    INVALID -->|否| REQUEST_FAILURE{"成功数为 0 且有 failed request?"}
    REQUEST_FAILURE -->|是| C4["4"]
    REQUEST_FAILURE -->|否| QUALITY{"sweep point / guard / qualification failed?"}
    QUALITY -->|是| C3["3"]
    QUALITY -->|否| C0["0"]
```

## 源码锚点

- `perf_benchmark/cli/entrypoint.py`
- `perf_benchmark/cli/runtime.py`
- `perf_benchmark/cli/direct_config.py`
- `perf_benchmark/config/loader.py`、`models.py`
- `perf_benchmark/application/components.py`、`assembly.py`
- `perf_benchmark/core/plugins.py`
