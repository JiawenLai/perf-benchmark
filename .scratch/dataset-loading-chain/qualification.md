# Dataset Loading Chain qualification

Qualified on 2026-08-07 against the external source:

`/Users/zcw/Downloads/sangfor/性能测试工具/swe_bench_openai_new_matched_v6`

## Deterministic cache-miss runs

Both independent empty-work-directory runs produced:

- source files/bytes: `9600` / `2047393833`
- raw/normalized/units/selected/rejected: `9600/9600/9600/9600/0`
- source hash: `bbab702d143f14702fd0fb9fbdf45f41515b768c28ff15f87f33ebb9ffe17d78`
- selection hash: `7c3031541463e5db59fc7886387bdaaa2b41f1f5d4a180859e854f3fc6f2e2b8`
- schema hash: `6786de4d1d28959c4f0123ac37508006eeb7a121fdeac535bbafcfb464ecd789`
- local artifact identity: `09d0bd2e6e2e210232c06d29102ca47305517ec419b6e1f41961f2864d0700f0`
- provenance: local `standard-files`, format `json`, loader `directory`
- hash/load concurrency: `8/8`

Run I completed prepare, preserve Orderer, all Selector, and a 256-unit feed window in
`9.970s` of measured stage time. Run J completed the same stages in `9.992s`.
Prepare RSS high-water was `432.3 MiB` and `427.3 MiB`; whole-process high-water was
`476.4 MiB` and `471.6 MiB`.

## Linux cgroup

The production image completed the same 9600-file chain under Docker Linux with
`memory.max=512 MiB`, no swap, a 12 MiB ingest batch, and a 4 MiB feed window.
Steady `memory.current` samples were `451.3 MiB` after prepare, `454.6 MiB` after
selection, and `458.3 MiB` after feed. Process RSS high-water was `384.3 MiB`.

Docker Desktop exposed only 2 vCPUs, so its approximately 50 second runtime is not a
reference performance result. `memory.peak` touched 512 MiB while Linux charged and
reclaimed the 2 GiB source/prepared file page cache; the container did not OOM. The
10-second performance receipt therefore comes from the 8-worker local runs above,
while the container run qualifies Linux cgroup compatibility and steady memory.

## Supply staircase

The highest public supply seam (`SelectionRef` through `SqliteWorkloadFeed` and
`calibrate_supply`) passed all confirmed profiles with both row and byte thresholds:

- 4 KiB text: at least 40,000 rows/s and 160 MiB/s
- 128 KiB text: at least 4,000 rows/s and 500 MiB/s
- 2 MiB localized multimodal input: at least 200 rows/s and 400 MiB/s
- 16 KiB per dynamic turn: at least 10,000 turns/s and 160 MiB/s

The focused test file completed in `2.19s`, below the ten-second qualification bound.
Calibration also enforces two-times consumption headroom before measured target I/O;
runtime starvation invalidation is covered separately by the Trial integration tests.

## Automated checks

- `956 passed, 2 skipped, 22 deselected` for the non-E2E suite (`14.52s` total)
- Ruff, compileall, code-size/import-boundary gates, and `git diff --check` passed
- skipped gates require the opt-in large-memory and isolated MySQL environments
