"""Frozen standalone quality evidence: no Run/Saver and no real service in tests."""
import json
from pathlib import Path

import pytest

from benchmarks import long_run_quality as quality
from perf_benchmark.pipeline.contracts.response_quality import QUALITY_REASONS


CORPUS = Path(__file__).parents[2] / 'benchmarks/long_run/quality-corpus.json'


def freeze(tmp_path, modes=('rules', 'mock'), **judge):
    path = tmp_path / 'manifest.json'
    quality.freeze(CORPUS, path, modes=modes, judge=dict(
        endpoint='http://127.0.0.1:1/judge', model='fixture', timeout_seconds=.05,
        enable_thinking=False) | judge)
    return path


def test_mock_and_rules_use_one_frozen_corpus_without_body_in_artifacts(tmp_path):
    manifest = freeze(tmp_path)
    report = quality.run(manifest, tmp_path / 'evidence')
    assert report['outcome'] == 'matched_frozen_expectations'
    assert report['checkers']['rules']['total']['samples'] == 14
    assert report['checkers']['rules']['total']['out_of_scope'] == 2
    assert report['checkers']['mock']['total']['applicable'] == 14
    assert report['checkers']['mock']['semantic_accuracy_evidence'] is False
    assert report['checkers']['rules']['total']['false_positive'] == 0
    assert report['checkers']['rules']['total']['false_negative'] == 0
    rows = [json.loads(line) for line in (tmp_path / 'evidence/evaluations.jsonl').read_text().splitlines()]
    assert len(rows) == 28
    rendered = ''.join(p.read_text() for p in (tmp_path / 'evidence').iterdir())
    for sample in quality.load_corpus(CORPUS)['samples']:
        assert sample['text'] not in rendered
    assert all(set(row['reason_codes']) <= QUALITY_REASONS for row in rows)
    with pytest.raises(FileExistsError):
        quality.run(manifest, tmp_path / 'evidence')


def test_accounting_separates_errors_uncertainty_and_out_of_scope():
    rows = [
        dict(category='normal_prose', expected='pass', status='fail', elapsed_s=.1),
        dict(category='incoherent', expected='fail', status='pass', elapsed_s=.2),
        dict(category='incoherent', expected='fail', status='inconclusive', elapsed_s=.3),
        dict(category='incoherent', expected='fail', status='error', elapsed_s=.4),
        dict(category='incoherent', expected=None, status='pass', elapsed_s=.1),
    ]
    counts = quality.summarize(rows)['total']
    assert counts['false_positive'] == 1
    assert counts['false_negative'] == 1
    assert counts['inconclusive'] == 1
    assert counts['error'] == 1
    assert counts['out_of_scope'] == 1
    assert counts['applicable'] == 4 and counts['decisive'] == 2
    assert counts['false_positive_rate'] == 1
    assert counts['false_negative_rate'] == pytest.approx(1 / 3)
    assert counts['decisive_coverage'] == .5
    assert quality.summarize([])['total']['false_negative_rate'] is None


def test_changed_corpus_or_source_is_rejected_before_evaluation(tmp_path, monkeypatch):
    manifest = freeze(tmp_path)
    frozen = json.loads(manifest.read_text())
    frozen['corpus']['sha256'] = '0' * 64
    manifest.write_text(json.dumps(frozen))
    with pytest.raises(ValueError, match='corpus_changed'):
        quality.run(manifest, tmp_path / 'evidence')
    assert not (tmp_path / 'evidence').exists()
    frozen['corpus']['sha256'] = quality.digest(CORPUS)
    frozen['source']['sha256'] = '0' * 64
    manifest.write_text(json.dumps(frozen))
    with pytest.raises(ValueError, match='source_changed'):
        quality.run(manifest, tmp_path / 'evidence')


def test_real_mode_retains_each_error_without_retry_or_raw_exception(tmp_path, monkeypatch):
    calls = []
    def failed(text, settings):
        calls.append(text)
        raise RuntimeError('PRIVATE_MODEL_OUTPUT')
    monkeypatch.setattr(quality, 'judge_answer', failed)
    manifest = freeze(tmp_path, modes=('real',))
    report = quality.run(manifest, tmp_path / 'evidence')
    assert len(calls) == 14
    assert report['outcome'] == 'unmet_frozen_expectations'
    assert report['checkers']['real']['total']['error'] == 14
    assert report['checkers']['real']['capacity_proven'] is False
    assert report['checkers']['real']['usage_available'] is False
    assert 'PRIVATE_MODEL_OUTPUT' not in ''.join(p.read_text() for p in (tmp_path / 'evidence').iterdir())


def test_freeze_rejects_credentials_in_url_and_duplicate_case_ids(tmp_path):
    with pytest.raises(ValueError):
        freeze(tmp_path, endpoint='http://user:password@host/judge')
    corpus = json.loads(CORPUS.read_text())
    corpus['samples'][1]['id'] = corpus['samples'][0]['id']
    path = tmp_path / 'corpus.json'
    path.write_text(json.dumps(corpus))
    with pytest.raises(ValueError, match='sample_identity'):
        quality.load_corpus(path)


def test_changed_frozen_rules_are_not_silently_ignored(tmp_path):
    manifest = freeze(tmp_path)
    frozen = json.loads(manifest.read_text())
    frozen['rules']['allowed_scripts'] = ['latin']
    manifest.write_text(json.dumps(frozen))
    with pytest.raises(ValueError, match='rules_changed'):
        quality.run(manifest, tmp_path / 'evidence')


def test_interruption_keeps_partial_evidence_and_no_retry(tmp_path, monkeypatch):
    calls = []
    def interrupted(text, settings):
        calls.append(text)
        if len(calls) == 2:
            raise KeyboardInterrupt()
        return 'pass', (), None
    monkeypatch.setattr(quality, 'judge_answer', interrupted)
    manifest = freeze(tmp_path, modes=('real',))
    with pytest.raises(KeyboardInterrupt):
        quality.run(manifest, tmp_path / 'evidence')
    report = json.loads((tmp_path / 'evidence/summary.json').read_text())
    assert report['outcome'] == 'interrupted'
    assert report['completed_samples'] == 1
    assert len(calls) == 2
    assert len((tmp_path / 'evidence/evaluations.jsonl').read_text().splitlines()) == 1
