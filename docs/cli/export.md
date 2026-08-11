# export

导出单个 Trial：

```bash
uv run perf-benchmark export --db results/run.db \
  --trial-id TRIAL_ID --format html --output report.html
```

导出一个 Run 的全部 Trial：

```bash
uv run perf-benchmark export --db results/run.db \
  --run-id RUN_ID --format xlsx --output report.xlsx
```

比较多个 Run：

```bash
uv run perf-benchmark export --db results/run.db \
  --run-ids RUN_A,RUN_B \
  --format html --output comparison.html
```

Comparison 始终导出全部当前 metric points，并以 `--run-ids` 中的第一个 Run 为 baseline。
