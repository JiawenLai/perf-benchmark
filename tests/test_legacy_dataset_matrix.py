from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).parents[1]
OLD_DATASET_REGISTRATIONS = set(
    """alpaca code-review costrict filtered gsm8k humaneval jsonkv longbench_v1
    math500 mbpp mediway mt-bench multiturn-loogle multiturn-sharegpt
    multiturn-synthetic openai-messages openqa random-audio random-mm random-rerank
    shakespeare sharegpt synthetic sznsh time-replay""".split()
)


def test_every_old_dataset_registration_has_one_migration_decision() -> None:
    text = (ROOT / "docs/legacy_dataset_matrix.md").read_text(encoding="utf-8")
    rows = re.findall(
        r"^\| `(implemented|retired)` \| (\d+) \| (.+) \|$", text, re.MULTILINE
    )
    classified = {}
    for status, count, names_text in rows:
        names = re.findall(r"`([^`]+)`", names_text)
        assert len(names) == int(count)
        for name in names:
            assert name not in classified
            classified[name] = status

    assert set(classified) == OLD_DATASET_REGISTRATIONS
