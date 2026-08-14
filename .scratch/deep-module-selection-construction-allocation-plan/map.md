# Ticket Map

## Dependency Graph

```text
01-delete-parallel-selection
        |
        +--> 02-deepen-workload-construction --+
        |                                       |
        +--> 03-unify-trial-allocation -------+--> 04-narrow-execution-plan-handoff
```

Tickets are implemented by one sub-agent each. Ticket 02 and 03 may proceed in parallel after 01.
