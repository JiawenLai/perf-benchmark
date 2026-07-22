# Refactoring result-equivalence audit

Audit date: 2026-07-22 (Asia/Shanghai)

## Scope and inputs

This audit compares the legacy runner with the refactored runner against the same live service:

- endpoint: `http://127.0.0.1:11434/v1/chat/completions`
- model: `qwen3.5:0.8b`
- dataset: the first two records of `open_qa.jsonl`
- concurrency: 1
- streaming: enabled
- maximum output tokens: 16
- warmup requests: 0
- request body alignment: `temperature=0.0`, `ignore_eos=false`
- repetitions: five alternating legacy/refactored runs

Authoritative inputs used for the audit:

- legacy database: `/tmp/perf-old-no-warm/openqa_dynamic.db`, `summary_data.key=6..10`
- refactored database: `/tmp/perf-new-no-warm/openqa-aligned.db`, runs ending in `330..334`

## Exact request facts

All five run pairs produced the same request facts:

| Fact | Legacy | Refactored | Tolerance | Verdict |
| --- | ---: | ---: | ---: | --- |
| Successful requests per run | 2/2 | 2/2 | exact | PASS |
| Prompt tokens, request 1 | 23 | 23 | exact | PASS |
| Prompt tokens, request 2 | 33 | 33 | exact | PASS |
| Completion tokens, request 1 | 16 | 16 | exact | PASS |
| Completion tokens, request 2 | 16 | 16 | exact | PASS |
| Total prompt tokens per run | 56 | 56 | exact | PASS |
| Total completion tokens per run | 32 | 32 | exact | PASS |

Across the audit this is 10/10 successful requests and 10/10 exact token-count matches.

## Formula equivalence

Every persisted summary was independently recomputed from its request rows using these canonical definitions:

- `TTFT = first_output - request_start`
- `E2E = request_complete - request_start`
- `TPOT = (request_complete - first_output) / (completion_tokens - 1)`
- `decode_throughput = 1000 / TPOT_ms`
- `ITL = mean(adjacent streamed-token arrival gaps)`

| Source | Maximum absolute residual over five runs and five metric families | Tolerance | Verdict |
| --- | ---: | ---: | --- |
| Legacy summary versus legacy request facts | `7.11e-15` | `1e-9` | PASS |
| Refactored summary versus refactored request facts | `1.78e-15` | `1e-9` | PASS |

This specifically verifies the corrected decode-throughput denominator: the first output token is excluded, so the numerator is `completion_tokens - 1`.

## Live timing comparison

Timing values are observations of a live local inference service, not deterministic serialization facts. Medians reduce the effect of one-off service stalls; pair range shows the remaining environmental variation.

| Metric | Legacy median | Refactored median | Absolute difference | Difference | Five-pair range |
| --- | ---: | ---: | ---: | ---: | ---: |
| Request throughput (req/s) | 1.837 | 2.126 | +0.289 | +15.72% | +3.61% … +41.67% |
| TTFT mean (ms) | 301.149 | 251.103 | -50.046 | -16.62% | -29.29% … +0.18% |
| TPOT mean (ms) | 15.803 | 14.563 | -1.240 | -7.85% | -47.04% … +6.41% |
| ITL mean (ms) | 15.803 | 14.563 | -1.241 | -7.85% | -47.04% … +6.41% |
| E2E mean (ms) | 539.484 | 469.545 | -69.939 | -12.96% | -29.19% … -3.10% |
| Decode mean (tok/s) | 63.317 | 68.669 | +5.351 | +8.45% | -5.56% … +47.24% |
| Output throughput (tok/s) | 29.396 | 34.019 | +4.622 | +15.72% | +3.61% … +41.67% |

The largest median shift is 16.62%. Individual pairs vary by as much as 47% because one legacy run stalled during decode; its own request facts and summary formula still agree exactly. The refactored client also reuses its connection pool across the two requests, which can improve the second request without changing metric semantics.

## Verdict

- Request outcome and token accounting: **equivalent**.
- TTFT, TPOT, ITL, E2E, and decode formulas: **equivalent**.
- Live timing values: **not numerically identical and not expected to be**; observed differences are service/client runtime variation, with no evidence of a refactoring-induced statistics error.
- The earlier decode-throughput over-counting regression was real and is fixed; reciprocal-TPOT and legacy MySQL projection tests protect the corrected behavior.

This small live sample proves result semantics and catches formula regressions. It is not a capacity or performance-significance study; such a study should use a longer alternating run with controlled server state.
