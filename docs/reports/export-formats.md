# 报告导出格式

`export` 支持 HTML、CSV 和 XLSX。HTML 适合浏览和比较，CSV 适合进一步分析，XLSX 适合交付表格。

```bash
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format html --output report.html
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format csv --output report.csv
uv run perf-benchmark export --db results/run.db --run-id RUN_ID --format xlsx --output report.xlsx
```
