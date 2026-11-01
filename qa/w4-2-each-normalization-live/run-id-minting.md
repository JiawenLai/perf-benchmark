# Wave-4 run id minting — W4-2

Pattern: `run-w4-` plus 12 lowercase hex digits.

`secrets.token_hex(6)` yields those 12 digits. Minting does not contact the Formal host and does not insert a SQLite run.

```bash
uv run python -c "from benchmarks.each_normalization_live import mint_run_id; print(mint_run_id())"
```

Each measured plugin on each engine needs its own id. Ids are distinct across engines and plugins. A published `run-` id from `normalization_results.md` (2026-10-28) is not a Wave-4 id. `run-w4-sg-norm` is not hex and is refused.

Soft-OK `no_host_requested`, `host_unavailable`, `service_down`, `live_contrast_not_executed`, and `not_reproduced` do not mint ids and do not invent them. `formal_done` stays false. `pass_rate` stays null. A minted id does not by itself claim 43/43.
