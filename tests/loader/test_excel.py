from openpyxl import Workbook

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.plugins.loader.excel import ExcelLoader


async def test_excel_streams_selected_sheet(tmp_path, stage_context) -> None:
    path = tmp_path / "data.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["question", "value"])
    sheet.append(["你好", 1])
    sheet.append(["tail", None])
    workbook.save(path)
    workbook.close()
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"source": str(path), "sheet": "Data"},
        run,
    )
    source = await ExcelLoader().open(run, ctx)
    try:
        rows = [
            row
            for batch in [batch async for batch in source.batches()]
            for row in batch.to_pylist()
        ]
    finally:
        await source.close()
    assert [row["question"] for row in rows] == ["你好", "tail"]
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1]
