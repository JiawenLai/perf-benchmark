from openpyxl import Workbook

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.dataset_cache import DatasetCache
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.plugins.loader import excel
from perf_benchmark.plugins.loader.excel import ExcelLoader


async def test_excel_streams_selected_sheet(tmp_path, stage_context) -> None:
    path = tmp_path / "data.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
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


async def test_excel_orders_multiple_files(tmp_path, stage_context) -> None:
    files = []
    for index in range(4):
        path = tmp_path / f"{index}.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = "Data"
        sheet.append(["value"])
        sheet.append([index])
        workbook.save(path)
        workbook.close()
        files.append(str(path))
    run = Run(name="loader")
    ctx = stage_context(
        "loader",
        {"source": files, "sheet": "Data"},
        run,
    )

    source = await ExcelLoader().open(run, ctx)
    try:
        rows = [
            row
            async for batch in source.batches()
            for row in batch.to_pylist()
        ]
    finally:
        await source.close()

    assert [row["value"] for row in rows] == [0, 1, 2, 3]
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1, 2, 3]


async def test_excel_cache_hit_does_not_open_workbook(
    tmp_path,
    stage_context,
    monkeypatch,
) -> None:
    path = tmp_path / "data.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Data"
    sheet.append(["value"])
    sheet.append([1])
    workbook.save(path)
    workbook.close()
    monkeypatch.setattr(
        DatasetCache,
        "default_root",
        staticmethod(lambda: tmp_path / "cache"),
    )

    async def read() -> list[dict]:
        run = Run(name="loader")
        ctx = stage_context(
            "loader",
            {"source": str(path), "sheet": "Data"},
            run,
        )
        ctx.run.config["streaming"]["dataset_cache"] = True
        source = await ExcelLoader().open(run, ctx)
        try:
            return [
                row
                async for batch in source.batches()
                for row in batch.to_pylist()
            ]
        finally:
            await source.close()

    first = await read()

    def fail(*args, **kwargs):
        raise AssertionError("cache hit must not initialize OpenPyXL")

    monkeypatch.setattr(excel._ExcelPlan, "infer_schema", fail)
    monkeypatch.setattr(excel._ExcelPlan, "open_shard", fail)

    assert await read() == first
