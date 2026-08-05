# 协议与 HTTP 流程

## 协议绑定与 client 构建

```mermaid
flowchart TD
    TARGET["TargetConfig"] --> KIND["protocol.kind"]
    KIND --> REGISTRY["PROTOCOLS.resolve"]
    REGISTRY --> DEFINITION["ProtocolDefinition<br/>client / target / streaming / input kinds / reserved fields"]
    TARGET --> RESERVED{"extra_body 覆盖 reserved field?"}
    RESERVED -->|是| FAIL["运行前 ValueError"]
    RESERVED -->|否| CAPABILITY{"adapter ModelInput kind 兼容?"}
    CAPABILITY -->|否| FAIL
    CAPABILITY -->|是| STREAM{"stream requested but unsupported?"}
    STREAM -->|是| FAIL
    STREAM -->|否| BINDING["frozen protocol-client binding"]
    BINDING --> BUILD["build_protocol_client"]
    TARGET --> MIDDLEWARES["frozen request middleware instances"]
    MIDDLEWARES --> BUILD
    BUILD --> CLIENT["TimedHttpClient subtype<br/>AioHttpTransport"]
```

## 内置协议能力映射

```mermaid
flowchart LR
    CHAT["ChatInput"] --> CHAT_PROTOCOLS["openai-chat / kts / mistral-chat<br/>openai-multimodal / mindie"]
    CHAT --> RESPONSES["openai-responses"]
    COMPLETION["CompletionInput"] --> COMPLETIONS["openai-completions"]
    EMBEDDING["EmbeddingInput"] --> EMBEDDINGS["openai-embeddings<br/>non-stream"]
    RERANK["RerankInput"] --> RERANKING["openai-rerank<br/>non-stream"]
    AUDIO["AudioInput"] --> AUDIO_PROTOCOL["openai-audio<br/>multipart"]
    CHAT_PROTOCOLS --> COMMON["RequestResult"]
    RESPONSES --> COMMON
    COMPLETIONS --> COMMON
    EMBEDDINGS --> COMMON
    RERANKING --> COMMON
    AUDIO_PROTOCOL --> COMMON
```

## 单次请求全链路

```mermaid
sequenceDiagram
    autonumber
    participant ENGINE as LoadEngine
    participant CLIENT as TimedHttpClient
    participant ENCODER as Protocol encoder
    participant MW as Request middlewares
    participant HTTP as AioHttpTransport
    participant TARGET as Inference service
    participant DECODER as Protocol decoder
    participant OBS as Response observer

    ENGINE->>CLIENT: execute(RequestSpec, observer)
    CLIENT->>ENCODER: encode ModelInput
    ENCODER-->>CLIENT: HttpRequest JSON or multipart
    CLIENT->>CLIENT: apply trace body/model overrides
    CLIENT->>MW: headers then timeout
    MW-->>CLIENT: immutable prepared HttpRequest
    CLIENT->>HTTP: send
    HTTP->>TARGET: aiohttp request
    TARGET-->>HTTP: status + byte stream
    alt non-200
        HTTP-->>CLIENT: bounded error body
        CLIENT-->>ENGINE: HTTP_ERROR RequestResult
    else 200
        loop response chunks
            HTTP-->>CLIENT: bytes + receive offset
            CLIENT->>DECODER: feed(HttpResponseChunk)
            DECODER-->>CLIENT: ResponseEvent*
            CLIENT->>OBS: accumulator.consume events
        end
        CLIENT->>DECODER: finish(final offset)
        DECODER-->>CLIENT: terminal events
        CLIENT-->>ENGINE: normalized SUCCESS RequestResult
    end
```

## 请求中间件顺序与安全边界

```mermaid
flowchart LR
    ENCODED["encoder HttpRequest"] --> TRACE["production trace overrides<br/>only declared envelope fields"]
    TRACE --> HEADERS["RequestHeaderMiddleware<br/>Authorization + approved extras + request ID"]
    HEADERS --> TIMEOUT["TimeoutMiddleware"]
    TIMEOUT --> TRANSPORT["AioHttpTransport.send"]
    EXTRA["extra_headers"] --> CONFLICT{"Authorization or request-ID conflict?"}
    CONFLICT -->|是| ERROR["配置阶段失败"]
    CONFLICT -->|否| HEADERS
    SECRETS["API key / header values"] -. "redaction set" .-> ERRORS["日志与 persisted diagnostics"]
```

## Chat / Completion SSE 与非流式 JSON

```mermaid
flowchart TD
    RESPONSE{"target.stream?"}
    RESPONSE -->|是| BUFFER["增量 byte buffer"]
    BUFFER --> FRAMES["规范 CRLF -> LF<br/>按 SSE blank line 拆 frame"]
    FRAMES --> JSON["解析 data JSON"]
    JSON --> EMBEDDED{"embedded error?"}
    EMBEDDED -->|是| PROTOCOL_ERROR["ProtocolDecodeError"]
    EMBEDDED -->|否| EVENTS{"payload content"}
    EVENTS -->|first delta| FIRST["ResponseFirstOutput"]
    EVENTS -->|text / reasoning| TEXT["TextDelta"]
    EVENTS -->|tool call| TOOL["ToolCallDelta"]
    EVENTS -->|usage| USAGE["UsageReceived"]
    EVENTS -->|terminal / DONE| COMPLETE["ResponseCompleted"]
    RESPONSE -->|否| WHOLE["bounded response JSON buffer"]
    WHOLE --> PARSE["parse one JSON object"]
    PARSE --> VALIDATE["validate choices/output/status"]
    VALIDATE --> FIRST
    VALIDATE --> TEXT
    VALIDATE --> TOOL
    VALIDATE --> USAGE
    VALIDATE --> COMPLETE
```

## OpenAI Responses 解码

```mermaid
flowchart TD
    EVENT{"Responses event.type"}
    EVENT -->|output_text.delta| OUTPUT["first-output once + TextDelta(text)"]
    EVENT -->|reasoning_text.delta| REASON["first-output once + TextDelta(reasoning)"]
    EVENT -->|function_call_arguments.delta| FUNCTION["first-output once + ToolCallDelta"]
    EVENT -->|response.completed| USAGE2["UsageReceived + ResponseCompleted"]
    EVENT -->|response.failed / incomplete| FAIL2["ProtocolDecodeError with server reason"]
    EVENT -->|other lifecycle event| IGNORE["no response fact"]
    NONSTREAM["non-stream response.output[]"] --> ITEM{"item.type"}
    ITEM -->|message/output_text| OUTPUT
    ITEM -->|function_call| FUNCTION
    NONSTREAM --> STATUS{"status failed/incomplete?"}
    STATUS -->|是| FAIL2
    STATUS -->|否| USAGE2
```

## Embedding / rerank 有界解析

```mermaid
flowchart LR
    BYTES["response bytes"] --> IJSON["ijson coroutine"]
    IJSON --> USAGE_ONLY["只保留 usage object"]
    USAGE_ONLY --> CLEAR["每次命中后清空 sendable_list"]
    CLEAR --> FINISH["finish parser"]
    FINISH --> EVENTS2["FirstOutput + Usage + Completed"]
    LARGE["embedding vectors / rerank documents"] -. "不保留" .-> IJSON
```

## Audio 与 multimodal 资源

```mermaid
flowchart TD
    INPUT{"input kind"}
    INPUT -->|AudioInput| FILE{"content_ref is file?"}
    FILE -->|否| ERROR2["ValueError before HTTP"]
    FILE -->|是| MULTIPART["MultipartBody<br/>scalar fields + one MultipartFile"]
    MULTIPART --> HTTP2["aiohttp FormData"]
    INPUT -->|ChatInput with local image| IMAGE["validate local path / media type"]
    IMAGE --> INLINE["inline as data URL in request body"]
    INLINE --> HTTP2
    HTTP2 --> DECODE["common stream/non-stream response decoder"]
```

## 结果与异常归一化

```mermaid
flowchart TD
    EXEC["client.execute"] --> OUTCOME{"result"}
    OUTCOME -->|success| SUCCESS["RequestOutcome.SUCCESS<br/>timings + tokens + generated text"]
    OUTCOME -->|HTTP non-200| HTTP_ERROR["HTTP_ERROR<br/>status + bounded/redacted body"]
    OUTCOME -->|asyncio timeout| TIMEOUT2["TIMEOUT"]
    OUTCOME -->|ProtocolDecodeError| PROTO["PROTOCOL_ERROR"]
    OUTCOME -->|other exception| CLIENT_ERROR["CLIENT_ERROR"]
    SUCCESS --> ENGINE2["LoadEngine completion policy"]
    HTTP_ERROR --> ENGINE2
    TIMEOUT2 --> ENGINE2
    PROTO --> ENGINE2
    CLIENT_ERROR --> ENGINE2
```

## 源码锚点

- `perf_benchmark/protocols/plugins.py`、`client.py`、`http.py`、`transport.py`
- `perf_benchmark/protocols/openai_chat.py`、`openai_responses.py`
- `perf_benchmark/protocols/openai_completions.py`、`openai_vectors.py`、`openai_audio.py`
- `perf_benchmark/protocols/media.py`
- `perf_benchmark/core/runtime.py`
