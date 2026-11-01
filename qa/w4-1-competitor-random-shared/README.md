# W4-1 evidence — competitor random + shared

CLEAR is `competitor_random_shared`. This directory is the Soft-OK evidence path for the draft. It is not Formal Done.

| File | What it is |
| --- | --- |
| `soft-ok-no-host.json` | `benchmarks/competitor_random_shared.py --no-probe`. Outcome `blocked_on_host`, reason `no_host_requested`. |
| `run-id-minting.md` | How to mint `run-w4-` + 12 lowercase hex ids when SWE runs the live remasure. |

`no_host_requested` is honesty. It is not `host_unavailable`. It does not close Formal while Eng prefers live. `formal_done` is false. `pass_rate` is null. The 2026-10-28 seven-tool MATRIX is not reused as this proof.

Live Formal remasure (random + shared-supported datasets, SGLang then vLLM, on `http://100.113.93.11:30000`) is SWE work after this draft. Record it with `--capture`. A capture that passes the gates is `live_remeasure_recorded` and still leaves `acceptance` at `not_yet_accepted`.

```bash
uv run python benchmarks/competitor_random_shared.py --no-probe --output qa/w4-1-competitor-random-shared/soft-ok-no-host.json
uv run python benchmarks/competitor_random_shared.py --capture path/to/live.json --no-probe --output qa/w4-1-competitor-random-shared/live-capture.json
```
