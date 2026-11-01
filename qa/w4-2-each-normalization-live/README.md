# W4-2 evidence — each normalization live

CLEAR is `each_normalization_live`. This directory is the Soft-OK evidence path for the draft. It is not Formal Done.

| File | What it is |
| --- | --- |
| `soft-ok-no-host.json` | `benchmarks/each_normalization_live.py --no-probe`. Outcome `blocked_on_host`, reason `no_host_requested`. |
| `run-id-minting.md` | How to mint `run-w4-` + 12 lowercase hex ids when SWE runs the live remasure. |

`no_host_requested` is honesty. It is not `host_unavailable`. It is not Formal Soft-OK. It does not close Formal while Eng prefers live. `formal_done` is false. `pass_rate` is null. `claimed_43_of_43` is false. The 2026-10-28 normalization tables are not reused as this proof.

Live Formal remasure (each in-scope normalization plugin, SGLang then vLLM, on `http://100.113.93.11:30000`, images `docker.xuanyuan.run/lmsysorg/sglang:latest` then `docker.xuanyuan.run/vllm/vllm-openai:latest`) is SWE work after this draft. Record it with `--capture`. A capture that passes the gates is `live_remeasure_recorded` and still leaves `acceptance` at `not_yet_accepted`.

Per-plugin labels `fail`, `template_limit`, `context_exceed`, `unsupported`, and `indeterminate` stay on the plugin. They are product outcomes of a capture. They are not environment Soft-OK paths, and they are not a 43/43 claim.

```bash
uv run python benchmarks/each_normalization_live.py --no-probe --output qa/w4-2-each-normalization-live/soft-ok-no-host.json
uv run python benchmarks/each_normalization_live.py --capture path/to/live.json --no-probe --output qa/w4-2-each-normalization-live/live-capture.json
```
