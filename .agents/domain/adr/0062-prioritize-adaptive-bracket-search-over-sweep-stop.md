---
status: accepted
---

# Prioritize adaptive bracket search over sweep stop

An adaptive Sweep evaluates declared seed Points in order and stops evaluating later seeds as soon as a
pass/fail bracket exists; it then completes the configured binary or interpolated refinement to the declared
concurrency tolerance. An optional Sweep Stop Criterion may terminate seed expansion only before a bracket is
formed, while hard failures always override both controls. This preserves the meaning of an SLO search while
still allowing fixed or unbracketed runs to stop on a user-defined metric.
