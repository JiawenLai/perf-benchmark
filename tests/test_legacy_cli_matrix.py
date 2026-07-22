from __future__ import annotations

import argparse
import re
from pathlib import Path

from perf_benchmark.cli import build_parser
from perf_benchmark.config.legacy_cli_arguments import (
    _add_common_arguments,
    _add_dynamic_arguments,
    _add_multi_turn_arguments,
)


ROOT = Path(__file__).parents[1]
OLD_FLAGS = set(
    """--api --api-key --apikey --base-url --best-of --burstiness
    --common-prefix-num-tokens-distribution --config --conversation-sampling --cycle
    --cycle-duration --dataset --dataset-path --dataset-type --disable-acc
    --disable-export-to-excel --disable-ignore-eos --disable-pbar
    --disable-push-to-mysql --disable-save-result --disable-stream --disable-thinking
    --disable-wait-client-send-all --disable-warm --dynamic-fixed-output-len
    --dynamic-max-concurrency --enable-early-stop --enable-shared-prefix --encoding
    --endpoint --export-col --extra-body --extra-headers --goodput --help --input-len
    --log-level --logprobs --max-active-conversations --max-concurrency --max-duration
    --max-num-conversations --max-samples --max-tokens --max-turns --metadata --model
    --no-html --num-clients --num-conversations --num-prompts
    --num-tokens-distribution --num-turns-distribution --output --output-len
    --output-num-tokens-distribution --parallel --per-user-replay
    --prefix-num-tokens-distribution --print-stats --profile --request-rate
    --response-mode --result-dir --result-filename --seed --sheet-name --shuffle
    --skip-first-turn --slo-logic --stop-slo --stop-strategy --synthetic
    --synthetic-base-dataset-path --synthetic-base-dataset-type --synthetic-input-len
    --synthetic-max-image-resolution --synthetic-mean --synthetic-multi-turn
    --synthetic-output-len --synthetic-prefix-len --synthetic-prefix-num
    --synthetic-prompt-num --synthetic-range-ratio --synthetic-sample-dist
    --synthetic-stddev --text-files --time-out --tokenizer-path --url
    --use-time-replay --version --warmup-num --warmup-percentages --warmup-step""".split()
)
STATUSES = {"implemented", "capability-gated", "equivalent-no-op", "new-command", "retired"}


def _options(parser: argparse.ArgumentParser) -> set[str]:
    result = set()
    for action in parser._actions:
        result.update(option for option in action.option_strings if option.startswith("--"))
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                result.update(_options(child))
    return result


def test_every_old_cli_flag_has_exactly_one_documented_decision() -> None:
    text = (ROOT / "docs/legacy_cli_matrix.md").read_text(encoding="utf-8")
    block = text.split("<!-- legacy-cli-matrix:start -->", 1)[1].split(
        "<!-- legacy-cli-matrix:end -->", 1
    )[0]
    rows = re.findall(r"^\| `([^`]+)` \| (\d+) \| (.+) \|$", block, re.MULTILINE)

    classified = {}
    for status, count, flags_text in rows:
        assert status in STATUSES
        flags = re.findall(r"`(--[a-zA-Z0-9_-]+)`", flags_text)
        assert len(flags) == int(count)
        for flag in flags:
            assert flag not in classified
            classified[flag] = status

    assert set(classified) == OLD_FLAGS


def test_current_parsers_recognize_every_classified_old_flag() -> None:
    legacy = argparse.ArgumentParser()
    _add_common_arguments(legacy)
    _add_dynamic_arguments(legacy)
    _add_multi_turn_arguments(legacy)

    assert OLD_FLAGS <= _options(legacy) | _options(build_parser())
