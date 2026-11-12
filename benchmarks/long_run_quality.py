"""Frozen standalone checker evidence; never a replacement for Run result facts."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import threading
import time

from perf_benchmark.core.response_quality import QualityJudgeSettings, QualityRulesSettings
from perf_benchmark.integrations.response_quality_judge import judge_answer
from perf_benchmark.runtime.response_quality_rules import check_rules


ROOT = Path(__file__).resolve().parents[1]
MODES = ('rules', 'mock', 'real')
CATEGORIES = {'normal_prose', 'code', 'multilingual', 'escaped_control_description',
              'control_characters', 'invalid_encoding', 'repetition_suspected', 'incoherent'}
NAME = re.compile(r'[a-z][a-z0-9_]{0,63}\Z')
SOURCES = ('benchmarks/long_run_quality.py', 'perf_benchmark/core/response_quality.py',
           'perf_benchmark/integrations/response_quality_judge.py',
           'perf_benchmark/runtime/response_quality_rules.py')


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value, *, exclusive=False):
    with Path(path).open('x' if exclusive else 'w') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def source():
    files = {name: digest(ROOT / name) for name in SOURCES}
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True,
                            text=True, check=False, timeout=10)
    return {'sha256': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
            'files': files, 'git_commit': commit.stdout.strip() if commit.returncode == 0 else None}


def load_corpus(path):
    raw = Path(path).read_bytes()
    if len(raw) > 1024 * 1024:
        raise ValueError('corpus_size')
    corpus = json.loads(raw)
    if set(corpus) != {'version', 'standard', 'label_provenance', 'samples'} or corpus['version'] != 1:
        raise ValueError('corpus_schema')
    samples = corpus['samples']
    if not isinstance(samples, list) or not 1 <= len(samples) <= 256:
        raise ValueError('corpus_sample_count')
    identities = set()
    for sample in samples:
        if set(sample) != {'id', 'category', 'label', 'text', 'expected'}:
            raise ValueError('sample_schema')
        if (not isinstance(sample['id'], str) or not NAME.fullmatch(sample['id'])
                or sample['id'] in identities):
            raise ValueError('sample_identity')
        identities.add(sample['id'])
        if sample['category'] not in CATEGORIES or sample['label'] not in {'good', 'bad'}:
            raise ValueError('sample_category')
        if not isinstance(sample['text'], str) or not 0 < len(sample['text'].encode()) <= 65536:
            raise ValueError('sample_text_size')
        expected = sample['expected']
        if (not isinstance(expected, dict) or set(expected) != {'rules', 'judge'}
                or expected['rules'] not in {'pass', 'fail', None}
                or expected['judge'] not in {'pass', 'fail'}):
            raise ValueError('sample_expectation')
        if ((sample['label'] == 'good' and expected != {'rules': 'pass', 'judge': 'pass'})
                or (sample['label'] == 'bad' and expected['judge'] != 'fail')
                or (expected['rules'] is None and sample['category'] != 'incoherent')):
            raise ValueError('sample_oracle_scope')
    return corpus


def freeze(corpus_path, manifest_path, *, modes=MODES, judge):
    corpus_path = Path(corpus_path).resolve()
    corpus = load_corpus(corpus_path)
    if not modes or len(set(modes)) != len(modes) or any(mode not in MODES for mode in modes):
        raise ValueError('checker_modes')
    settings = QualityJudgeSettings.parse(judge, active=True)
    manifest = {'version': 1, 'frozen_at': now(), 'modes': list(modes),
                'corpus': {'path': str(corpus_path), 'sha256': digest(corpus_path),
                           'samples': len(corpus['samples']), 'standard': corpus['standard']},
                'source': source(), 'judge': asdict(settings), 'rules': asdict(QualityRulesSettings()),
                'criteria': 'Every applicable frozen pass/fail expectation must match; errors and inconclusive are separate unmet outcomes.',
                'attempts_per_sample': 1, 'concurrency': 1,
                'capacity_claim': 'Serial diagnostic only; no target-RPS capacity acceptance.'}
    write(manifest_path, manifest, exclusive=True)
    return manifest


@contextmanager
def mock_server(samples):
    """An explicit gold-replay HTTP fixture, never semantic-accuracy evidence."""
    gold = {hashlib.sha256(case['text'].encode()).hexdigest(): case for case in samples}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 1024 * 1024:
                self.send_error(413)
                return
            body = json.loads(self.rfile.read(length))
            case = gold.get(hashlib.sha256(body['messages'][-1]['content'].encode()).hexdigest())
            if case is None:
                self.send_error(400)
                return
            status = case['expected']['judge']
            verdict = {'status': status, 'reason_codes': [] if status == 'pass' else [case['category']], 'score': None}
            payload = json.dumps({'choices': [{'message': {'content': json.dumps(verdict)}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/judge'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def summarize(rows):
    def counts(group):
        result = dict.fromkeys(('samples', 'applicable', 'out_of_scope', 'expected_pass', 'expected_fail',
                              'true_negative', 'true_positive', 'false_positive', 'false_negative',
                              'inconclusive', 'error', 'decisive', 'matched'), 0)
        for row in group:
            expected, status = row['expected'], row['status']
            result['samples'] += 1
            if status in {'error', 'inconclusive'}:
                result[status] += 1
            if expected is None:
                result['out_of_scope'] += 1
                continue
            result['applicable'] += 1
            result['expected_' + expected] += 1
            if status in {'pass', 'fail'}:
                result['decisive'] += 1
                result['matched'] += status == expected
                key = {('pass', 'pass'): 'true_negative', ('pass', 'fail'): 'false_positive',
                       ('fail', 'pass'): 'false_negative', ('fail', 'fail'): 'true_positive'}[expected, status]
                result[key] += 1
        for key, numerator, denominator in (
                ('false_positive_rate', 'false_positive', 'expected_pass'),
                ('false_negative_rate', 'false_negative', 'expected_fail'),
                ('decisive_coverage', 'decisive', 'applicable')):
            result[key] = result[numerator] / result[denominator] if result[denominator] else None
        return result
    return {'total': counts(rows), 'categories': {category: counts([row for row in rows if row['category'] == category])
                                                 for category in sorted({row['category'] for row in rows})}}


def run(manifest_path, output):
    manifest = json.loads(Path(manifest_path).read_text())
    if (manifest['version'] != 1 or manifest['attempts_per_sample'] != 1
            or manifest['concurrency'] != 1 or not manifest['modes']
            or len(set(manifest['modes'])) != len(manifest['modes'])
            or any(mode not in MODES for mode in manifest['modes'])):
        raise ValueError('manifest_execution_plan')
    if QualityRulesSettings.parse(manifest['rules']) != QualityRulesSettings():
        raise ValueError('rules_changed')
    corpus_path = Path(manifest['corpus']['path'])
    if digest(corpus_path) != manifest['corpus']['sha256']:
        raise ValueError('corpus_changed')
    if source()['sha256'] != manifest['source']['sha256']:
        raise ValueError('source_changed')
    corpus = load_corpus(corpus_path)
    settings = QualityJudgeSettings.parse(manifest['judge'], active=True)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    write(output / 'manifest.json', manifest)
    started = now()
    rows = []
    interrupted = False
    try:
        with (output / 'evaluations.jsonl').open('x') as stream:
            for mode in manifest['modes']:
                if mode == 'mock':
                    with mock_server(corpus['samples']) as endpoint:
                        mock = QualityJudgeSettings.parse(asdict(settings) | {'endpoint': endpoint, 'api_key_env': None}, active=True)
                        evaluate(corpus['samples'], mode, mock, rows, stream)
                else:
                    evaluate(corpus['samples'], mode, settings, rows, stream)
    except BaseException:
        interrupted = True
        raise
    finally:
        checkers = {}
        for mode in manifest['modes']:
            selected = [row for row in rows if row['checker'] == mode]
            checkers[mode] = summarize(selected) | {
                'semantic_accuracy_evidence': mode == 'real', 'capacity_proven': False,
                'evidence_kind': {'rules': 'structural_fixture_results', 'mock': 'gold_replay_protocol_only',
                                  'real': 'human_labeled_sample_judge'}[mode],
                'usage_available': False, 'usage_unavailable_reason': 'checker_api_does_not_expose_usage',
                'elapsed_check_s': sum(row['elapsed_s'] for row in selected),
                'observed_serial_checks_per_second': (len(selected) / sum(row['elapsed_s'] for row in selected)) if selected else None}
        complete = len(rows) == len(corpus['samples']) * len(manifest['modes'])
        matched = complete and all(value['total']['matched'] == value['total']['applicable']
                                   and not value['total']['error'] for value in checkers.values())
        report = {'version': 1, 'started_at': started, 'finished_at': now(),
                  'corpus_sha256': manifest['corpus']['sha256'], 'source_sha256': manifest['source']['sha256'],
                  'outcome': 'interrupted' if interrupted else ('matched_frozen_expectations' if matched else 'unmet_frozen_expectations'),
                  'completed_samples': len(rows), 'planned_evaluations': len(corpus['samples']) * len(manifest['modes']),
                  'checkers': checkers}
        write(output / 'summary.json', report)
    return report


def evaluate(samples, mode, settings, rows, stream):
    for sample in samples:
        started = time.perf_counter()
        try:
            if mode == 'rules':
                status, reasons = check_rules(sample['text'], QualityRulesSettings())
                score = None
            else:
                status, reasons, score = judge_answer(sample['text'], settings)
        except Exception:
            status, reasons, score = 'error', ('execution_error',), None
        row = {'case_id': sample['id'], 'category': sample['category'], 'label': sample['label'],
               'checker': mode, 'expected': sample['expected']['rules' if mode == 'rules' else 'judge'],
               'status': status, 'reason_codes': list(reasons), 'score': score,
               'input_chars': len(sample['text']), 'input_bytes': len(sample['text'].encode()),
               'elapsed_s': time.perf_counter() - started}
        rows.append(row)
        stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
        stream.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    freezing = commands.add_parser('freeze')
    freezing.add_argument('--corpus', type=Path, default=ROOT / 'benchmarks/long_run/quality-corpus.json')
    freezing.add_argument('--output', type=Path, required=True)
    freezing.add_argument('--modes', nargs='+', choices=MODES, default=list(MODES))
    freezing.add_argument('--endpoint', required=True)
    freezing.add_argument('--model', required=True)
    freezing.add_argument('--timeout-seconds', type=float, required=True)
    freezing.add_argument('--api-key-env')
    freezing.add_argument('--enable-thinking', choices=('true', 'false'))
    running = commands.add_parser('run')
    running.add_argument('--manifest', type=Path, required=True)
    running.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'freeze':
        freeze(args.corpus, args.output, modes=args.modes, judge=dict(endpoint=args.endpoint, model=args.model,
               timeout_seconds=args.timeout_seconds, api_key_env=args.api_key_env,
               enable_thinking=None if args.enable_thinking is None else args.enable_thinking == 'true'))
        print(json.dumps({'outcome': 'frozen', 'manifest': str(args.output)}))
        return 0
    report = run(args.manifest, args.output)
    print(json.dumps({'outcome': report['outcome'], 'evaluations': report['completed_samples']}))
    return 0 if report['outcome'] == 'matched_frozen_expectations' else 1


if __name__ == '__main__':
    raise SystemExit(main())
