# 报告导出格式

`export` 支持 HTML、统计 CSV、请求明细 CSV 和 XLSX。HTML 使用统一的
`Metric × Statistic × Window` 矩阵；CSV 使用规范长表；XLSX 将统计、请求明细和元信息分 sheet。

```bash
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format html --output report.html
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format csv --output report.csv
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format xlsx --output report.xlsx
uv run perf-benchmark export --db results/run.db --trial-id TRIAL_ID --format requests-csv --output requests.csv
```

`csv` 不再混入请求明细。统计行固定包含 Trial、窗口边界、指标、统计值、单位和 availability；
需要 Attempt/request 明细时显式选择 `requests-csv`。Run Comparison 的 CSV/XLSX 同样使用长表，
第一个 Run 是 baseline，并为可比较数值保存相对变化百分比；baseline 缺失、unavailable 或为零时，
相对变化保留空值和明确 reason。Comparison HTML 将 Point Summary 与 Trial Statistics 分层并支持筛选。
