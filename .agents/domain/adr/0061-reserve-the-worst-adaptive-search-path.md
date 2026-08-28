---
status: accepted
---

# Reserve the worst adaptive search path

An adaptive SLO Run prepares one immutable Prepared Workload before Load Execution. When Point Allocation
is `reuse`, its unique candidate demand is the largest possible Point demand. When Point Allocation is
`disjoint`, preparation reserves the maximum candidate sum over a valid path for the selected search method.
Binary reserves the required seed prefix plus the worst midpoint-refinement path within one possible
passing/failing bracket. The default interpolated method reserves the seed prefix plus the largest refinement
sequence within one worst bracket because a result-driven estimate may advance only one concurrency at a time.
For bracket `(L, U)` and concurrency tolerance `T`, it adds at most `max(0, U - L - T)` refinement Points; when
Candidate Demand grows with concurrency, the worst sequence is `U-1, U-2, ..., L+T`. It neither assumes `T = 1` nor
reserves unrelated brackets or the whole integer domain. Reserving only two bracket endpoints can exhaust the
workload before the search reaches its declared tolerance. Candidates reserved for an unvisited path remain
unused.
