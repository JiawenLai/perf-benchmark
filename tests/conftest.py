from pathlib import Path

import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from perf_benchmark.core.models import Run, Trial
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry
from perf_benchmark.pipeline.context import RunContext, StageContext
from perf_benchmark.pipeline.payloads import PayloadStore
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.fixture
def tokenizer_path(tmp_path: Path) -> Path:
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    path = tmp_path / "tokenizer.json"
    tokenizer.save(str(path))
    return path


@pytest.fixture
def stage_context(tmp_path: Path):
    def create(stage: str, settings: dict | None = None, run: Run | None = None) -> StageContext:
        domain_run = run or Run(name="contract")
        trial = Trial(id="trial")
        domain_run.register_trial(trial)
        dispatcher = EventDispatcher(
            domain_run, HookRegistry(), {},
            HookContext(domain_run.id, domain_run.name, tmp_path),
        )
        config = {
            "streaming": {
                "reader_batch_rows": 2,
                "target_batch_bytes": "16KiB",
                "max_batch_bytes": "64KiB",
                "prefetch_batches": 1,
                "memory_limit": "64MB",
                "dataset_cache": False,
            },
            "pipeline": {stage: {"plugin": "fixture", "settings": settings or {}}},
        }
        context = RunContext(
            domain_run.id, domain_run.name, config, tmp_path, dispatcher,
            CancellationToken(), PayloadStore(tmp_path), trial,
        )
        return StageContext(context, stage, "fixture", settings or {})
    return create
