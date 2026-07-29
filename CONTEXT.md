# Performance Benchmarking Context

This context describes reproducible LLM inference workloads and the facts produced while executing
them. Its language separates workload demand, physical execution, admission, and later reporting.

## Language

**Logical Request**:
One workload demand derived from an independent item or one conversation turn, with one stable
identity and exactly one terminal outcome.
_Avoid_: Request attempt, HTTP request

**Attempt**:
One actual protocol execution of a Logical Request; a retry is a new Attempt for the same Logical
Request.
_Avoid_: Retry request, logical request

**Permit**:
A time-bound opportunity produced by an open-loop arrival process to admit one Logical Request.
_Avoid_: Request, token

**Rejected Request**:
A Logical Request terminated by admission before any Attempt starts.
_Avoid_: HTTP failure, unmet permit

**Deferred Request**:
A non-terminal Logical Request waiting for another admission opportunity.
_Avoid_: Rejected request, failed request

**Expired Request**:
A Deferred Request that reaches the Trial boundary without admission.
_Avoid_: Timeout attempt, rejected request

**Unmet Permit**:
A Permit that expires without admitting or rejecting a Logical Request.
_Avoid_: Rejected request, expired request

**Session**:
One stateful execution of a prepared conversation within a Trial. It executes one or more Turns in
order and preserves conversation continuity between them; an independent request is not a Session.
_Avoid_: Conversation trace, Independent Request, Logical Request

**Post-process Execution**:
One actual export or remote-sync invocation against persisted benchmark facts.
_Avoid_: Run output, current export state
