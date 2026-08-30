import json

from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.loader.openqa_jsonl import OpenQAJsonLinesLoader


async def test_loader_only_loads_raw_records(tmp_path, stage_context) -> None:
    source = tmp_path / "openqa.jsonl"
    source.write_text(
        json.dumps({"question": "q", "chatgpt_answers": ["a"]}) + "\n"
    )
    run = Run(name="loader")

    result = await OpenQAJsonLinesLoader().load(
        run,
        stage_context("loader", {"source": str(source)}, run),
    )

    assert result is run
    assert run.raw_records == [{"question": "q", "chatgpt_answers": ["a"]}]
    assert run.trials == []
    assert [event["name"] for event in run.events] == ["loader.record.loaded"]
