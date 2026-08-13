# 运行与协议时序图

## Trial phase、Feed 与 LoadEngine

```mermaid
sequenceDiagram
    autonumber
    participant APP as TrialPhaseExecutor
    participant FEED as ParquetWorkloadFeed
    participant POLICY as ResolvedSchedulingPolicy
    participant ENGINE as LoadEngine
    participant PUB as EventPublisher
    participant CLIENT as ProtocolClient

    APP->>FEED: construct(rank_start, rank_count, bounds)
    APP->>POLICY: resolve scheduling binding for phase
    APP->>PUB: record_trial_scheduling(typed policy facts)
    APP->>ENGINE: run_trial(immutable TrialInput)
    loop deterministic tick
        ENGINE->>ENGINE: completion first, then timers
        ENGINE->>FEED: fetch_units_async(max_units, max_bytes)
        FEED-->>ENGINE: bounded WorkloadUnit batch
        ENGINE->>POLICY: decide(immutable snapshot)
        POLICY-->>ENGINE: typed SchedulingCommand
        ENGINE->>ENGINE: validate/apply command
        ENGINE->>CLIENT: execute(RequestSpec, observer)
        CLIENT-->>ENGINE: RequestResult
        ENGINE->>PUB: publish lifecycle / timing / terminal event
    end
    ENGINE->>ENGINE: duration boundary -> drain -> cleanup
    ENGINE-->>APP: TrialSummary + runtime diagnostics
    APP->>FEED: close idempotently
```

## 独立请求、Permit 与 retry

```mermaid
sequenceDiagram
    participant FEED as WorkloadFeed
    participant ENGINE as LoadEngine
    participant ADMISSION as AdmissionPolicy
    participant CLIENT as ProtocolClient
    participant FACTS as FactPublisher

    FEED-->>ENGINE: IndependentRequest candidate
    alt capacity arrival
        ENGINE->>ENGINE: verify in_flight < limit
    else open-loop Permit
        ENGINE->>FACTS: PermitCreated(due_offset)
        ENGINE->>ENGINE: check buffer/capacity/source
        alt unavailable
            ENGINE->>FACTS: PermitUnmet(reason)
        end
    else historical replay
        ENGINE->>ENGINE: schedule candidate due offset
    end
    ENGINE->>ADMISSION: decide(RequestAdmissionSnapshot)
    alt AdmitRequest
        ADMISSION-->>ENGINE: AdmitRequest command
        ENGINE->>CLIENT: Attempt A1(request_id=R)
        CLIENT-->>ENGINE: RequestResult
        ENGINE->>ADMISSION: completion snapshot
        alt retry policy
            ADMISSION-->>ENGINE: RetryTurn / retry command
            ENGINE->>FACTS: RequestRetried(R)
            ENGINE->>CLIENT: Attempt A2(request_id=R, new attempt_id)
            CLIENT-->>ENGINE: terminal result
        else terminal
            ENGINE->>FACTS: RequestCompleted/Failed/Cancelled
        end
    else DeferRequest
        ADMISSION-->>ENGINE: DeferRequest(due_ns)
        ENGINE->>ENGINE: bounded deferred heap
    else RejectRequest
        ADMISSION-->>ENGINE: RejectRequest
        ENGINE->>FACTS: admission terminal without Attempt
    end
```

## Session、Turn、context 与 think time

```mermaid
sequenceDiagram
    participant FEED as WorkloadFeed
    participant ENGINE as SessionTrialState
    participant ADMISSION as SessionAdmissionPolicy
    participant READY as ReadySelectionPolicy
    participant CONTEXT as ContextPolicy
    participant CLIENT as ProtocolClient
    participant FACTS as FactPublisher

    FEED-->>ENGINE: ConversationTraceRef
    ENGINE->>ADMISSION: choose(SessionSchedulerSnapshot)
    ADMISSION-->>ENGINE: ActivateSession
    ENGINE->>FACTS: SessionStarted
    ENGINE->>FEED: fetch_turn_async(unit_id, ordinal=0)
    FEED-->>ENGINE: first Turn
    ENGINE->>READY: choose(ready candidates)
    READY-->>ENGINE: DispatchTurn
    ENGINE->>CONTEXT: build(session state, turn)
    CONTEXT-->>ENGINE: ChatInput with context
    ENGINE->>CLIENT: execute Turn Attempt
    CLIENT-->>ENGINE: RequestResult
    alt final Turn success
        ENGINE->>FACTS: SessionCompleted + RequestCompleted
    else next Turn
        ENGINE->>CONTEXT: on_result(state, turn, result)
        ENGINE->>FEED: fetch_turn_async(next ordinal)
        FEED-->>ENGINE: next Turn
        ENGINE->>CONTEXT: session_think_time_ns(...)
        ENGINE->>ENGINE: ready immediately or schedule bounded timer
    else Turn failure
        ENGINE->>ADMISSION: error policy on_error(turn_failures)
        alt retry / skip
            ADMISSION-->>ENGINE: retry or advance Turn
        else end Session
            ENGINE->>FACTS: SessionFailed
        else abort Trial
            ENGINE->>FACTS: terminalize affected runtime
        end
    end
```

## HTTP 请求与响应事件

```mermaid
sequenceDiagram
    participant ENGINE as LoadEngine
    participant CLIENT as TimedHttpClient
    participant ENCODER as Encoder
    participant MW as RequestMiddlewares
    participant HTTP as AioHttpTransport
    participant SERVER as ModelService
    participant DECODER as Decoder
    participant OBS as ResponseObserver

    ENGINE->>CLIENT: execute(RequestSpec)
    CLIENT->>ENCODER: encode typed ModelInput
    ENCODER-->>CLIENT: HttpRequest
    CLIENT->>MW: apply trace overrides, headers, timeout
    MW-->>CLIENT: prepared request
    CLIENT->>HTTP: send
    HTTP->>SERVER: HTTP request
    SERVER-->>HTTP: status + chunks
    HTTP-->>CLIENT: stream bytes with receive timestamp
    loop each chunk
        CLIENT->>DECODER: feed(chunk)
        DECODER-->>CLIENT: ResponseEvent*
        CLIENT->>OBS: consume(first output / usage / token events)
    end
    CLIENT->>DECODER: finish()
    DECODER-->>CLIENT: ResponseCompleted or ProtocolDecodeError
    CLIENT-->>ENGINE: RequestResult(outcome, timings, usage)
```

源码锚点：`application/phase_execution.py`、`application/scheduling.py`、`application/workload_feed.py`、
`engine/load_engine.py`、`engine/runtime_state.py`、`engine/session_runtime_state.py`、`protocols/`。
