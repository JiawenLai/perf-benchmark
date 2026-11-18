"""Keep AISBench's full native display contract separate from legacy cross-tool aliases."""

import copy
import csv
import json

import pytest

from benchmarks.cross_tool_runners import evalscope_aisbench


STATS = ["Average", "Min", "Max", "Median", "P75", "P90", "P99", "N"]


def write_native(output, stage):
    folder = output / "native" / stage / "performances" / "mock-chat"
    folder.mkdir(parents=True)
    common = {
        "Benchmark Duration": "175.25 ms", "Total Requests": 2, "Failed Requests": 0,
        "Success Requests": 2, "Concurrency": 1.23, "Max Concurrency": 2,
        "Request Throughput": "11.4123 req/s", "Total Input Tokens": 4,
        "Total Generated Tokens": 3, "Input Token Throughput": "22.8245 token/s",
        "Output Token Throughput": "17.1183 token/s", "Total Token Throughput": "39.9429 token/s",
    }
    source = folder / "fixed-prompt.json"
    source.write_text(json.dumps({name: {stage: value} for name, value in common.items()}))
    rows = {
        "E2EL": "100.1 ms", "TTFT": "22.0 ms", "ITL": "16.3 ms", "TPOT": "8.2 ms",
        "InputTokens": 2.0, "OutputTokens": 1.5,
        "OutputTokenThroughput": "29.4123 token/s", "PrefillTokenThroughput": "99.95 token/s",
    }
    with source.with_suffix(".csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Performance Parameters", "Stage", *STATS])
        for metric, value in rows.items():
            writer.writerow([metric, stage, *([value] * 7), 2])
    return source


def test_extract_aisbench_keeps_every_native_field_and_both_stages(tmp_path):
    (tmp_path / "adapter_result.json").write_text('{"stream":true}')
    write_native(tmp_path, "stable")
    write_native(tmp_path, "total")

    extracted = evalscope_aisbench.extract_aisbench(tmp_path)

    tables = extracted["native_tables"]
    assert set(tables) == {"total", "stable"}
    for table in tables.values():
        assert len(table["common"]) == 12
        assert len(table["request"]) == 8
        assert table["common"]["Total Token Throughput"] == "39.9429 token/s"
        assert set(table["request"]["E2EL"]) == set(STATS)
        assert table["request"]["PrefillTokenThroughput"]["Min"] == "99.95 token/s"
        assert table["request"]["InputTokens"]["N"] == 2
        assert table["request"]["OutputTokens"]["P75"] == 1.5
    assert extracted["ttft_mean_ms"] == 22.0
    assert extracted["duration_s"] == pytest.approx(0.17525)
    assert len(extracted["native_sources"]) == 4


def test_duplicate_stage_metric_is_rejected(tmp_path):
    (tmp_path / "adapter_result.json").write_text('{"stream":true}')
    source = write_native(tmp_path, "total").with_suffix(".csv")
    with source.open("a") as output:
        output.write(source.read_text().splitlines()[1] + "\n")

    with pytest.raises(ValueError, match="E2EL"):
        evalscope_aisbench.extract_aisbench(tmp_path)


@pytest.mark.parametrize(
    "change,path",
    [
        (lambda t: t.pop("stable"), "stable"),
        (lambda t: t.update(extra=None), "extra"),
        (lambda t: t["total"]["request"].pop("TTFT"), "TTFT"),
        (lambda t: t["total"]["request"]["TTFT"].pop("P90"), "P90"),
        (lambda t: t["total"]["request"]["TTFT"].update(P75="1.2345 s"), "P75"),
        (lambda t: t["total"]["request"]["TTFT"].update(P75="1.2346 ms"), "P75"),
        (lambda t: t["total"]["request"]["TTFT"].update(N=3), "N"),
        (lambda t: t["total"]["common"].update(Concurrency=None), "Concurrency"),
        (lambda t: t.update(stable={"common": {}, "request": {}}), "stable"),
    ],
)
def test_comparison_rejects_missing_extra_units_rounding_counts_and_absence(change, path):
    from benchmarks.cross_tool_runners.aisbench_tables import compare_tables

    expected = {
        "stable": None,
        "total": {
            "common": {"Concurrency": 1.0},
            "request": {"TTFT": {"P75": "1.2345 ms", "P90": "2.0 ms", "N": 2}},
        },
    }
    actual = copy.deepcopy(expected)
    actual["total"]["request"]["TTFT"]["P90"] = "2.0000 ms"
    compare_tables(expected, actual)
    change(actual)
    with pytest.raises(ValueError, match=path):
        compare_tables(expected, actual)


def test_reader_rejects_conflicting_absence_and_wrong_units_per_statistic():
    from benchmarks.cross_tool_runners.aisbench_tables import read_aisbench_profile

    record = {
        "formula_version": "aisbench-5205238-v1", "statistics": {"value": 4}, "statistic_metadata": {"value": {
            "unit": "requests", "availability": "available", "unavailable_reason": None,
        }},
    }

    class Reader:
        def metric_windows(self, *args, **kwargs):
            return [
                {"window": "aisbench_total", "availability": "available", "unavailable_reason": None},
                {"window": "aisbench_stable", "availability": "unavailable", "unavailable_reason": "stable_stage_not_found"},
            ]

        def metric_points(self, *args, window, **kwargs):
            return {"Total Requests": record} if window == "aisbench_total" else {}

    with pytest.raises(ValueError, match="missing.*E2EL|E2EL.*missing"):
        read_aisbench_profile(Reader(), "r", "t")
    record["statistic_metadata"]["value"]["unit"] = "tokens"
    with pytest.raises(ValueError, match="Total Requests"):
        read_aisbench_profile(Reader(), "r", "t")
    record["statistic_metadata"]["value"].update(unit="requests", availability="unavailable")
    with pytest.raises(ValueError, match="Total Requests"):
        read_aisbench_profile(Reader(), "r", "t")


def test_missing_input_coverage_is_not_accepted_as_a_native_omission():
    from benchmarks.cross_tool_runners.aisbench_tables import read_aisbench_profile

    class MissingUsage:
        def metric_windows(self, *args, **kwargs):
            return [{"window": "aisbench_total", "availability": "available", "unavailable_reason": None}]

        def metric_points(self, *args, **kwargs):
            return {"InputTokens": {
                "formula_version": "aisbench-5205238-v1", "statistics": {"Average": None}, "statistic_metadata": {"Average": {
                    "unit": "tokens", "availability": "unavailable",
                    "unavailable_reason": "missing_prompt_tokens",
                }},
            }}

    with pytest.raises(ValueError, match="missing_prompt_tokens"):
        read_aisbench_profile(MissingUsage(), "r", "t")


def test_native_nonfinite_spellings_remain_distinct():
    from benchmarks.cross_tool_runners.aisbench_tables import compare_tables

    compare_tables("nan req/s", "nan req/s")
    with pytest.raises(ValueError):
        compare_tables("nan req/s", "inf req/s")


def test_reader_rejects_extra_profile_stage():
    from benchmarks.cross_tool_runners.aisbench_tables import read_aisbench_profile

    class ExtraStage:
        def metric_windows(self, *args, **kwargs):
            return [{"window": f"aisbench_{stage}", "availability": "available", "unavailable_reason": None}
                    for stage in ("total", "stable", "unexpected")]

        def metric_points(self, *args, **kwargs):
            return {}

    with pytest.raises(ValueError, match="unexpected"):
        read_aisbench_profile(ExtraStage(), "r", "t")


def test_native_bare_nan_common_value_has_a_lossless_json_representation(tmp_path):
    from benchmarks.cross_tool_runners.aisbench_tables import read_native_tables

    source = write_native(tmp_path, "total")
    common = json.loads(source.read_text())
    common["Concurrency"]["total"] = float("nan")
    source.write_text(json.dumps(common))
    tables = read_native_tables(source)
    assert tables["total"]["common"]["Concurrency"] == "NaN"
    json.dumps(tables, allow_nan=False)


@pytest.mark.parametrize("missing", ["Max Concurrency", "Min", "OutputTokenThroughput"])
def test_truncated_default_native_table_is_rejected(tmp_path, missing):
    from benchmarks.cross_tool_runners.aisbench_tables import read_native_tables

    source = write_native(tmp_path, "total")
    if missing == "Max Concurrency":
        common = json.loads(source.read_text())
        del common[missing]
        source.write_text(json.dumps(common))
    else:
        path = source.with_suffix(".csv")
        with path.open(newline="") as stream:
            rows = list(csv.reader(stream))
        if missing == "Min":
            index = rows[0].index(missing)
            for row in rows:
                row.pop(index)
        else:
            rows = [row for row in rows if row[0] != missing]
        with path.open("w", newline="") as stream:
            csv.writer(stream).writerows(rows)
    with pytest.raises(ValueError, match=missing):
        read_native_tables(source)


def test_oracle_replays_partial_and_absent_usage_objects_verbatim():
    from benchmarks.cross_tool_runners.aisbench_oracle import Wire

    row = {"start_ns": 1, "success": True, "input_tokens": 7, "output_tokens": 0,
           "events": [{"kind": "content", "time_ns": 2}]}
    wire = Wire([row])
    wire.post()
    assert json.loads(wire.payload({"kind": "usage", "usage": {"prompt_tokens": 3, "completion_tokens": 2}}))["usage"] == {
        "prompt_tokens": 3, "completion_tokens": 2,
    }
    assert json.loads(wire.payload({"kind": "usage", "usage": {"prompt_tokens": 7}}))["usage"] == {"prompt_tokens": 7}
    assert json.loads(wire.payload({"kind": "content", "usage": {"prompt_tokens": None}}))["usage"] == {"prompt_tokens": None}
    assert "usage" not in json.loads(wire.payload({"kind": "response"}))


@pytest.mark.parametrize("duration,change,metric", [
    ("175.25 ms", "drop", "Max Concurrency"),
    ("175.25 ms", "drop", "Input Token Throughput"),
    ("0.0 ms", "add", "Total Token Throughput"),
])
def test_native_common_values_are_validated_per_stage(tmp_path, duration, change, metric):
    from benchmarks.cross_tool_runners.aisbench_tables import read_native_tables

    source = write_native(tmp_path, "stable")
    common = json.loads(source.read_text())
    common["Benchmark Duration"]["stable"] = duration
    if duration == "0.0 ms":
        common["Request Throughput"]["stable"] = "inf req/s"
        for rate in ("Input Token Throughput", "Output Token Throughput", "Total Token Throughput"):
            del common[rate]["stable"]
    if change == "drop":
        del common[metric]["stable"]
    else:
        common[metric]["stable"] = "0.0 token/s"
    source.write_text(json.dumps(common))
    with pytest.raises(ValueError, match=metric):
        read_native_tables(source)


def test_oracle_preserves_both_prediction_components_for_retries():
    from benchmarks.cross_tool_runners.aisbench_oracle import Wire

    wire = Wire([{"start_ns": 1}])
    event = {"kind": "content", "text": "a b", "reasoning": "first "}
    delta = json.loads(wire.payload(event))["choices"][0]["delta"]
    assert delta == {"content": "a b", "reasoning_content": "first "}


def test_oracle_can_replay_recorded_json_and_still_terminates_on_done():
    from benchmarks.cross_tool_runners.aisbench_oracle import Wire

    wire = Wire([{"start_ns": 1}])
    recorded = {"id": "real-fixture", "choices": [], "usage": {"prompt_tokens": 17}}
    assert json.loads(wire.payload({"kind": "usage", "payload": recorded})) == recorded
    assert wire.payload({"kind": "done", "payload": recorded}) == "[DONE]"
