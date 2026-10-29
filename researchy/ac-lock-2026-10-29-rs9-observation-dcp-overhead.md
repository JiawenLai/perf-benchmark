# AC LOCK — RS-9 Observation depth / DCP profiling / overhead contrast

Tip HARD: `df982c9e1b1400d7c39b7e5b19f18f6a0a635c74` (master after #105 RS-3).

Notion: https://app.notion.com/p/40891aaf20ca81209a0ac75fed8d4550

Epic: https://app.notion.com/p/40891aaf20ca819a9cbff4c1afdb0550

Wave-2 stamp: Eng order 3rd, after #104 RS-1 and #105 RS-3.

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: DCP capability honesty and Observation on/off overhead honesty. Getting DCP working on WSL is not required. CLEAR means those two labels are honest, and Researchy CLEAR∥QA Mac can rerun this contract. CLEAR does not mean “must get DCP working on WSL”.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

Kept published summary: WSL DCGM 三字段 OK；DCP profiling 不支持；监控开/关同条件未验收.

## HARD AC

1. Tip and cites. Cite this lock, the Notion card, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (row “Observation 深度与开销”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `researchy/real-serving-open-issues-map-2026-10-28.md` RS-9, and the gather (`RESULTS.md`, `sglang_observation_cache_findings.md`, `observation.md`, plus the seven-tool files for the observation-off matrix). Wave-2 Eng order 3rd, after #104 RS-1 and #105 RS-3. Do not redo #104, #105, #97, or #99–#103.
2. History stays. Do not rewrite the published 2026-10-28 tables. Do not invent that DCP profiling worked. Keep “WSL DCGM 三字段 OK；DCP profiling 不支持；监控开/关同条件未验收”.
3. DCP capability honesty. Label DCP profiling as unsupported / unavailable on the documented WSL environment. The Soft-OK label is `unsupported on WSL`. Point at a required host that would support profiling. Never invent DCP. Never upgrade “monitoring link up” into “DCP profiling supported” or “zero overhead”.
4. Observation on/off overhead. The observe-only contract labels on versus off. The gather has no same-condition overhead number, so the published label is not-yet-accepted. A later exact measured delta may be attached to a new run id; it does not rewrite the published row and does not set a zero-overhead claim. Link-up alone is not that delta.
5. Soft-OK. `unsupported on WSL`, offline / service down, not-reproduced, and not-yet-accepted must not invent durations or fake profiling passes. A live port must not start a full Observation fleet run. The required-host pointer carries no DCP samples and no DCP duration.
6. Provenance. One monitoring environment is not a fleet claim. RS-1 or RS-3 being done does not close RS-9. Alloy metric rename is out; do not reopen it.
7. Scope is RS-9 only. No homepage, dig, #91, RS-2, RS-6, embedding/rerank, RS-10–RS-12, soft-core shrink, formula change, ProtocolError loosen, or 43/43 claim.
8. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
9. CLEAR is DCP capability honesty plus Observation on/off overhead honesty. It is not a claim that profiling is now supported, that overhead is zero, or that DCP must be made to work on WSL. Researchy CLEAR∥QA Mac dual-green is outside this change; this repository records the contract those reviews can rerun.

## Soft-OK paths

- `unsupported on WSL`: the documented Windows WDDM/WSL2 host, three basic DCGM fields passed, DCP profiling unsupported / unavailable. `required_host` points at a host where DCGM DCP profiling is supported. `dcp_samples`, `dcp_duration_s`, and `profiling_passed` stay empty / false.
- Offline, or `:30000` down: no new run id, no overhead number, no DCP number, no Observation fleet run.
- On/off contrast absent from the gather, or a new attempt that does not reproduce it: `not_yet_accepted` or `not_reproduced`. No invented overhead number.
- Port open: `live_contrast_not_executed`. Do not launch the 45-second Observation runs to paint the card green.

## Out of scope

dig HOLD. Homepage. #91. Wave-2 siblings other than this row. Do not reopen #104, #105, #97, or #99–#103. Do not shrink soft core. Do not change a formula. Do not loosen ProtocolError. Do not claim 43/43. Alloy metric rename stays closed and is not redone here.

## Where the contract is checked

- Observe-only labeler: `benchmarks/observation_dcp_overhead.py`
- Narrative a reviewer can read: `docs/research/observation-dcp-overhead-2026-10-29.md`
- Behavior tests: `tests/performance/test_observation_dcp_overhead.py`

The 2026-10-28 comparison tables, the 45-second link checks, and the cache `?` tables are inputs. This lock does not edit them.

```bash
uv run python benchmarks/observation_dcp_overhead.py
uv run pytest tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `dcp_capability_and_overhead`. `clear_means` is `DCP capability honesty + Observation on/off overhead honesty`. `clear_does_not_mean` is `must get DCP working on WSL`. `dcp.verdict` on the documented host is `unsupported_on_wsl`. `overhead.status` is `not_yet_accepted`. `zero_overhead` is false. `alloy.reopened` is false.
