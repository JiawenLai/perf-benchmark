---
status: accepted
---

# Keep Session Turn order under Ready Selection

After a successful or retried Turn reaches a scheduling boundary, the runtime may select a Waiting Session
according to a Ready Session Selection policy such as round-robin or random. Selection applies only to Session
identity; the selected Session must dispatch its next ordered Turn and cannot skip, reorder, or randomly sample
its Turns. Any optional uniform or exponential timing/probability rule is a separate Session Dispatch Pacing
policy and must not be used to reinterpret Session membership or Turn order.
