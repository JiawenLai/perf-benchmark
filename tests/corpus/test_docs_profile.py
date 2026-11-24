import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def test_full_docs_profile_reads_past_the_example_row_cap(tmp_path):
    source = tmp_path / "codefeedback.jsonl"
    rows = [
        {"query": f"Explain {index}", "answer": "An example answer", "lang": lang}
        for index, lang in enumerate(["python"] * 10 + ["javascript"])
    ]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable, "scripts/profile-doc-dataset.py", "examples/codefeedback.yaml",
            "--source", str(source), "--expected-rows", str(len(rows)),
            "--tokenizer", "examples/scenarios/fixtures/tokenizer",
            "--provenance", "Local CodeFeedback fixture",
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    profile = json.loads(result.stdout)
    assert profile["coverage"] == "full"
    assert profile["sourceRows"] == 11
    assert profile["requests"] == profile["metrics"]["input"]["n"] == 10
