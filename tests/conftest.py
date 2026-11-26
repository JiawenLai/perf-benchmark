from pathlib import Path
from types import MappingProxyType

import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.registry import PluginSpec, StageBinding
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.fixture(autouse=True)
def isolated_result_sealing(tmp_path_factory, monkeypatch):
    """Share coordination within each test, never with the user's live Runs."""
    from perf_benchmark.plugins.saver.sqlite import archive

    root = tmp_path_factory.mktemp("result-sealing")
    monkeypatch.setattr(archive, "_sealing_root", lambda: root)


@pytest.fixture
def private_sealing_root(tmp_path, monkeypatch):
    """Keep immediate-archive assertions independent of other local Run writers."""
    from perf_benchmark.plugins.saver.sqlite import archive

    root = tmp_path / "sealing-coordination"
    root.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: root)
    return root


@pytest.fixture
def tokenizer_path(tmp_path: Path) -> Path:
    from transformers import PreTrainedTokenizerFast

    tokenizer = Tokenizer(WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    path = tmp_path / "tokenizer"
    PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="[UNK]").save_pretrained(path)
    return path


@pytest.fixture
def synthetic_tokenizer_path(tmp_path: Path) -> Path:
    from transformers import PreTrainedTokenizerFast

    vocab = {"[UNK]": 0} | {f"token{i}": i for i in range(1, 65)}
    tokenizer = Tokenizer(WordLevel(vocab, unk_token="[UNK]"))
    path = tmp_path / "synthetic-tokenizer"
    PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="[UNK]").save_pretrained(path)
    return path


@pytest.fixture
def run_context(tmp_path: Path):
    stores = []

    def create(stage: str, settings: dict | None = None, run: Run | None = None) -> RunContext:
        domain_run = run or Run(name="contract")
        dispatcher = EventDispatcher(
            domain_run,
            HookRegistry(),
            {},
            HookContext(domain_run.id, domain_run.name, tmp_path),
        )
        parsed = MappingProxyType(dict(settings or {}))
        spec = PluginSpec(
            "fixture",
            stage,
            lambda value: object(),
            "fixture",
            lambda value: value,
        )
        bindings = MappingProxyType({stage: StageBinding(spec, parsed, object())})
        context = RunContext(
            bindings,
            tmp_path,
            dispatcher,
            CancellationToken(),
            BlobStore(),
        )
        stores.append(context.payloads)
        return context

    yield create
    for store in stores:
        store.close()


@pytest.fixture
def stage_context(run_context):

    def create(stage: str, settings: dict | None = None, run: Run | None = None):
        context = run_context(stage, settings, run)
        from perf_benchmark.pipeline import context as contexts
        cls = getattr(contexts, stage.title() + "Context")
        from dataclasses import fields
        return cls(**{field.name: getattr(context, field.name) for field in fields(cls) if hasattr(context, field.name)})

    return create


@pytest.fixture
def trial_context(run_context):
    def create(stage, settings=None, run=None):
        domain_run = run or Run(name="contract")
        trial = Trial(id="trial")
        domain_run.register_trial(trial)
        return run_context(stage, settings, domain_run).for_trial(domain_run, trial)

    return create
