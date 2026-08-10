# 统一 LoadEngine 流程

## Trial modes 到统一 policy

```mermaid
flowchart TD
    WORKLOAD{"Trial mode / workload policy"}
    WORKLOAD -->|fixed-concurrency| FC["capacity arrival<br/>independent admission<br/>max_in_flight=concurrency"]
    WORKLOAD -->|request-rate| RR["global Permit sequence<br/>independent admission"]
    WORKLOAD -->|historical-replay| HR["candidate historical due offsets<br/>independent admission"]
    WORKLOAD -->|fixed-active-sessions| FS["capacity Session activation<br/>ready / think / context / error policies"]
    WORKLOAD -->|session-request-rate| SR["global Turn Permit sequence<br/>Session activation + ready selection"]
    FC --> RESOLVED["ResolvedSchedulingPolicy"]
    RR --> RESOLVED
    HR --> RESOLVED
    FS --> RESOLVED
    SR --> RESOLVED
    RESOLVED --> INPUT["immutable TrialInput"]
    INPUT --> LOOP["LoadEngine.run_trial"]
```

公开配置的 `trials.kind` 只有 `closed-loop`、`open-loop` 和 `historical`；Session workload policy
仍可作为内部 `WorkloadUnit` 语义进入同一解析边界。所有差异都解析为 arrival、admission、
ready-selection、think-time、context 和 error policy，任何模式都不拥有各自 runner。

## 确定性 async loop

```mermaid
flowchart TD
    START["建立 runtime state + monotonic origin"] --> ARRIVAL{"arrival_mode=Permit?"}
    ARRIVAL -->|是| SCHEDULE_PERMIT["schedule first Permit"]
    ARRIVAL -->|否| PROBE["start event-loop lag probe"]
    SCHEDULE_PERMIT --> PROBE
    PROBE --> TICK["read monotonic clock once"]
    TICK --> REFERENCES["observe bounded references / lag sample"]
    REFERENCES --> COMPLETION{"next completion by dispatch sequence?"}
    COMPLETION -->|是| COMPLETE["apply typed completion command"]
    COMPLETE --> TICK
    COMPLETION -->|否| BOUNDARY{"duration boundary reached?"}
    BOUNDARY -->|是| DRAIN["terminalize overdue permits<br/>begin/continue drain"]
    DRAIN --> DONE{"no in-flight Attempt?"}
    DONE -->|是| CLEANUP["idempotent cleanup + final snapshot"]
    DONE -->|否| TIMEOUT{"drain deadline reached?"}
    TIMEOUT -->|是| DRAIN_ERROR["TrialDrainTimedOut + error cleanup"]
    TIMEOUT -->|否| WAIT_DRAIN["wait completion until deadline"]
    WAIT_DRAIN --> TICK
    BOUNDARY -->|否| TIMERS["activate due deferred / think timers"]
    TIMERS --> FILL["fill input buffer within unit/byte capacity"]
    FILL --> RESCAN{"completion became ready?"}
    RESCAN -->|是| COMPLETE
    RESCAN -->|否| COMMAND["Permit / candidate due / capacity decision"]
    COMMAND -->|progress| TICK
    COMMAND -->|none| EXHAUSTED{"source exhausted and runtime idle?"}
    EXHAUSTED -->|是| CLEANUP
    EXHAUSTED -->|否| WAIT["wait for completion, timer, Permit or feed"]
    WAIT --> TICK
```

同一 tick 中固定优先级为 `completion > timer > input > Permit/candidate dispatch`；多个 completion 按
dispatch sequence，多个 timer 按 `(due_ns, stable_sequence)`。

## typed scheduling command

```mermaid
flowchart LR
    STATE["bounded mutable runtime state"] --> SNAPSHOT["immutable SchedulingSnapshot"]
    SNAPSHOT --> POLICY["ResolvedSchedulingPolicy.decide<br/>同步、无 I/O"]
    POLICY --> CANDIDATE{"candidate command"}
    CANDIDATE --> ACTIVATE["ActivateSession"]
    CANDIDATE --> ADMIT["AdmitRequest"]
    CANDIDATE --> DEFER["DeferRequest"]
    CANDIDATE --> REJECT["RejectRequest"]
    CANDIDATE --> DISPATCH["DispatchTurn"]
    POLICY --> COMPLETION2{"completion command"}
    COMPLETION2 --> COMPLETE_REQ["CompleteRequest"]
    COMPLETION2 --> RETRY["RetryTurn"]
    COMPLETION2 --> ADVANCE["AdvanceSession"]
    COMPLETION2 --> END["EndSession"]
    COMPLETION2 --> ABORT["AbortTrial"]
    ACTIVATE --> ENGINE["Engine validates and mutates state"]
    ADMIT --> ENGINE
    DEFER --> ENGINE
    REJECT --> ENGINE
    DISPATCH --> ENGINE
    COMPLETE_REQ --> ENGINE
    RETRY --> ENGINE
    ADVANCE --> ENGINE
    END --> ENGINE
    ABORT --> ENGINE
    ENGINE -. "domain facts" .-> EVENTS["EventPublisher"]
```

Policy 不得 sleep、发布事件、创建 ID 或直接访问 queue/heap/task collection。

## 独立请求 admission

```mermaid
flowchart TD
    UNIT["IndependentRequest from feed"] --> BUFFER["bounded ready buffer"]
    BUFFER --> OFFER{"到达机会"}
    OFFER -->|capacity| CAP["in_flight below limit"]
    OFFER -->|Permit| PERMIT["PermitCreated"]
    OFFER -->|historical| DUE["candidate due offset reached"]
    CAP --> SNAP["RequestAdmissionSnapshot"]
    PERMIT --> AVAILABLE{"candidate + capacity available?"}
    AVAILABLE -->|否| UNMET["PermitUnmet<br/>不积累 debt"]
    AVAILABLE -->|是| SNAP
    DUE --> SNAP
    SNAP --> DECISION{"admission decision"}
    DECISION -->|admit| SCHEDULE["allocate request_id / attempt_id<br/>dispatch Attempt"]
    DECISION -->|defer| TIMER["move to bounded deferred heap"]
    DECISION -->|reject| REJECTED["terminal Rejected Request<br/>无 Attempt"]
    TIMER -->|due| BUFFER
    SCHEDULE --> RESULT["RequestResult"]
    RESULT --> TERMINAL["logical terminal or retry"]
```

## Session 与 Turn

```mermaid
flowchart TD
    TRACE["ConversationTraceRef"] --> SESSION_BUFFER["bounded Session candidates"]
    SESSION_BUFFER --> ACTIVATE_OPP{"capacity or Session Permit"}
    ACTIVATE_OPP --> ACTIVATE2["ActivateSession<br/>allocate session_id"]
    ACTIVATE2 --> FIRST["fetch ordered first Turn"]
    FIRST --> READY["ready candidate collection"]
    READY --> SELECT["ready-selection policy<br/>FIFO / random / round-robin"]
    SELECT --> CONTEXT["context policy builds ChatInput"]
    CONTEXT --> DISPATCH2["DispatchTurn<br/>one in-flight per Session"]
    DISPATCH2 --> RESULT2{"Attempt result"}
    RESULT2 -->|success + next Turn| ABSORB["context policy absorbs result"]
    ABSORB --> FETCH["fetch next ordered Turn"]
    FETCH --> THINK["think-time delay"]
    THINK -->|zero| READY
    THINK -->|positive| HEAP["bounded thinking timer heap"]
    HEAP -->|due| READY
    RESULT2 -->|success + last Turn| COMPLETE_SESSION["SessionCompleted"]
    RESULT2 -->|failure| ERROR_POLICY{"Session error policy"}
    ERROR_POLICY -->|retry| DISPATCH2
    ERROR_POLICY -->|skip / continue| FETCH
    ERROR_POLICY -->|end| FAILED_SESSION["SessionFailed"]
    ERROR_POLICY -->|abort| ABORT2["abort Trial"]
```

## Logical Request / Attempt retry

```mermaid
sequenceDiagram
    participant ENGINE as LoadEngine
    participant POLICY as Error policy
    participant CLIENT as ProtocolClient
    participant FACTS as Event publisher

    ENGINE->>CLIENT: Attempt A1(request_id=R, attempt_id=A1)
    CLIENT-->>ENGINE: failed RequestResult
    ENGINE->>POLICY: completion snapshot(turn_failures=n)
    alt RetryTurn
        POLICY-->>ENGINE: RetryTurn(A1 completion)
        ENGINE-->>FACTS: RequestRetried(request_id=R)
        ENGINE->>CLIENT: Attempt A2(request_id=R, attempt_id=A2)
        CLIENT-->>ENGINE: terminal RequestResult
        ENGINE-->>FACTS: one Logical Request terminal + both Attempt facts
    else EndSession / CompleteRequest
        POLICY-->>ENGINE: terminal command
        ENGINE-->>FACTS: one terminal Logical Request fact
    else AbortTrial
        POLICY-->>ENGINE: AbortTrial
        ENGINE-->>FACTS: terminal facts for affected runtime state
    end
```

## Logical Request 状态

```mermaid
stateDiagram-v2
    [*] --> pending: 创建需求
    pending --> ready: 进入有界 buffer
    ready --> admission_pending: policy decision
    admission_pending --> deferred: DeferRequest
    deferred --> ready: due timer
    admission_pending --> rejected: RejectRequest
    admission_pending --> admitted: AdmitRequest
    ready --> expired: Trial boundary
    deferred --> expired: Trial boundary
    admitted --> scheduled: assign dispatch sequence
    scheduled --> in_flight: start Attempt
    scheduled --> cancelled: cancelled before execution
    in_flight --> streaming: first output
    in_flight --> succeeded: success
    in_flight --> failed: HTTP / protocol / client failure
    in_flight --> timed_out: timeout
    in_flight --> cancelled: cleanup
    streaming --> succeeded: response complete
    streaming --> failed: stream failure
    streaming --> timed_out: stream timeout
    streaming --> cancelled: cleanup
    rejected --> [*]
    expired --> [*]
    succeeded --> [*]
    failed --> [*]
    timed_out --> [*]
    cancelled --> [*]
```

Retry 创建新 Attempt；Logical Request 只有最终一次终态。

## Session 状态

```mermaid
stateDiagram-v2
    [*] --> candidate: prepared conversation
    candidate --> ready: active capacity granted
    candidate --> expired: Trial boundary
    ready --> active_turn: dispatch current Turn
    active_turn --> thinking: success and next Turn
    active_turn --> completed: final Turn success
    active_turn --> failed: error policy ends Session
    active_turn --> cancelled: drain / cancellation
    thinking --> ready: timer due
    thinking --> cancelled: drain / cancellation
    completed --> [*]
    failed --> [*]
    expired --> [*]
    cancelled --> [*]
```

## duration boundary 与 drain

```mermaid
flowchart TD
    BOUNDARY["observe duration boundary"] --> STOP["禁止创建新 Attempt"]
    STOP --> PERMITS["将已到期/后续边界内 Permit 记为 unmet"]
    STOP --> PENDING{"runtime kind"}
    PENDING -->|independent| EXPIRE["ready/deferred -> Expired Request"]
    PENDING -->|Session| END_IDLE["终止无 in-flight Session<br/>清空 pending/ready/thinking"]
    EXPIRE --> INFLIGHT{"仍有 Attempt?"}
    END_IDLE --> INFLIGHT
    INFLIGHT -->|否| COMPLETE_DRAIN["TrialDraining -> cleanup"]
    INFLIGHT -->|是| DEADLINE{"drain deadline?"}
    DEADLINE -->|未到| WAIT2["只等待 completion"]
    WAIT2 --> INFLIGHT
    DEADLINE -->|到达| CANCEL_ALL["TrialDrainTimedOut<br/>cancel and settle Attempts"]
    CANCEL_ALL --> CLEAN["发布唯一 terminal facts<br/>clear all references"]
```

## 有界运行状态

```mermaid
flowchart LR
    LIMITS["frozen TrialLimits"] --> INPUT["max_buffered_units / bytes"]
    LIMITS --> ATTEMPTS["max_in_flight"]
    LIMITS --> SESSIONS["max_active_sessions"]
    LIMITS --> CONTEXT2["max_context_bytes per Session"]
    INPUT --> DIAG["high-water + remaining diagnostics"]
    ATTEMPTS --> DIAG
    SESSIONS --> DIAG
    CONTEXT2 --> DIAG
    TIMERS2["deferred / think / candidate / Permit refs"] --> DIAG
    DIAG --> INVARIANT{"normal completion remaining_* = 0?"}
    INVARIANT -->|否| FAILURE["scheduler invariant failure"]
    INVARIANT -->|是| SUMMARY["immutable TrialSummary"]
```

## 源码锚点

- `perf_benchmark/application/controllers.py`、`scheduling.py`
- `perf_benchmark/engine/trial.py`
- `perf_benchmark/engine/load_engine.py`
- `perf_benchmark/engine/runtime_state.py`、`session_runtime_state.py`
- `perf_benchmark/engine/admission.py`、`arrival.py`、`session.py`
- `perf_benchmark/core/runtime.py`、`events.py`
