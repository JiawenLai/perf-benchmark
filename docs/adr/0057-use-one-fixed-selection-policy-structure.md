---
status: accepted
---

# Use one fixed Selection Policy structure

Selection configuration is one typed structure with two optional, orthogonal constraints: an input-token
range and a per-User-Key quota. Both may be present and apply to the same candidate population; neither is
represented as a selector list, separate Orderer binding, or arbitrary composition DSL. With both absent the
policy is `all`, and Selection Demand remains the only source of required quantity. Input-token bounds apply
first, the default Selection Order then establishes priority, the per-User-Key quota retains each user's
highest-priority candidates, and Selection Demand limits the final total. A resulting shortfall is terminal
when Pool exhaustion is `fail`; with `cycle`, all surviving candidates form the finite reusable Pool, while
zero survivors remains terminal.
