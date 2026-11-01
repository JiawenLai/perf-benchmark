# Wave-4 run id minting — W4-1

Pattern: `run-w4-` plus 12 lowercase hex digits.

`secrets.token_hex(6)` yields those 12 digits. Minting does not contact the Formal host and does not insert a SQLite run.

```bash
uv run python -c "from benchmarks.competitor_random_shared import mint_run_id; print(mint_run_id())"
```

Each measured cell in a live capture needs its own id. Ids are distinct across engines, datasets, and tools. A published `run-` id from 2026-10-28 is not a Wave-4 id. `run-w4-sg-salt` is not hex and is refused.

Soft-OK `no_host_requested`, `host_unavailable`, `live_contrast_not_executed`, and `not_reproduced` do not mint ids and do not invent them. `formal_done` stays false.
