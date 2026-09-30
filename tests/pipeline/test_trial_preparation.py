import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.contracts import PreparationFact
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.mark.parametrize('cancelled', [False, True])
async def test_trial_preparation_failure_or_cancel_prevents_formal_requests(tmp_path, tokenizer_path, cancelled):
    source = tmp_path/'input.jsonl'
    source.write_text('{"input":"hello"}')
    database = tmp_path/'result.sqlite'
    config = {'pipeline': {
        'loader': {'plugin':'hf-datasets', 'settings': {'dataset':'json', 'split':'train', 'data_files':[str(source)]}},
        'normalization': {'plugin':'embedding', 'settings': {'tokenizer_path':str(tokenizer_path)}},
        'selector': {'plugin':'all', 'settings':{}},
        'executor': {'plugin':'openai-embeddings', 'settings': {'base_url':'http://127.0.0.1:1', 'model':'model'}},
        'scheduler': {'plugin':'single-turn-closed-loop', 'settings': {'max_concurrency':1}},
        'metrics': {'plugin':'standard', 'settings':{}},
        'saver': {'plugin':'sqlite', 'settings': {'path':str(database)}}, 'exporter':{},
    }}
    token = CancellationToken()
    class Preparation:
        async def prepare(self, trial, cancellation, corpus, executor):
            with pytest.raises(TypeError):
                trial.request_parameters['max_tokens'] = 1
            if cancelled:
                cancellation.cancel('user_cancelled')
                return PreparationFact('test', 0, 0, 'unknown')
            raise RuntimeError('preparation failed')
    if cancelled:
        run = await Coordinator().execute(config, base_dir=tmp_path, cancellation=token, preparation=Preparation())
        assert run.status == 'cancelled'
    else:
        with pytest.raises(RuntimeError, match='preparation failed'):
            await Coordinator().execute(config, base_dir=tmp_path, cancellation=token, preparation=Preparation())
    reader = SQLiteResultReader(database)
    run_id, = reader.run_ids()
    assert reader.run_record(run_id).status == ('cancelled' if cancelled else 'failed')
    assert tuple(reader.iter_turn_records(run_id)) == ()
    assert tuple(reader.iter_attempt_records(run_id)) == ()
    assert len(reader.trials(run_id)) == 1
