from copy import deepcopy

from perf_benchmark.plugins.metrics.standard.comparison import compare


class Reader:
    def __init__(self, value, *, identity='r', valid=True):
        self.value, self.identity, self.valid = value, identity, valid
        self.conditions: dict = {'model': {'status': 'observed', 'value': 'model'},
            'cache': {'status': 'declared', 'value': 'reset'},
            'source_identity': {'status': 'observed', 'value': {'revision': 'a' * 40}}}
    def run_ids(self): return (self.identity,)
    def measurements(self, *args, **kwargs): return {'evidence': {'conditions': deepcopy(self.conditions)}}
    def trials(self, *args):
        return ({'trial_id': 't', 'status': 'succeeded', 'validity': {'execution_status': 'succeeded', 'status': 'pass' if self.valid else 'indeterminate'},
                 'parameters': {'request_parameters': {}}, 'load_profile': {'target_concurrency': 1}},)
    def metric_points(self, *args, **kwargs):
        return {'e2e': {'unit': 's', 'statistics': {'p99': self.value}, 'availability': 'available'}}


def test_difference_only_without_threshold_and_regression_requires_valid_evidence():
    baseline, candidate = Reader(1), Reader(2, identity='candidate')
    spec: dict = {'metrics': [{'metric': 'e2e'}]}
    assert compare(baseline, candidate, spec)['metrics'][0]['decision'] == 'difference_only'
    assert compare(baseline, candidate, spec)['repetitions'] == [
        {'selected': 1, 'valid': 1, 'invalid': 0, 'declared_expected': []},
        {'selected': 1, 'valid': 1, 'invalid': 0, 'declared_expected': []}]
    spec['metrics'][0]['max_regression_ratio'] = .1
    assert compare(baseline, candidate, spec)['metrics'][0]['decision'] == 'regression'
    candidate.valid = False
    assert compare(baseline, candidate, spec)['metrics'][0]['decision'] == 'indeterminate'
    candidate.valid = True
    candidate.conditions['model']['value'] = 'different'
    result = compare(baseline, candidate, spec)
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['decision'] == 'indeterminate'
    spec['allowed_changes'] = ['model']
    assert compare(baseline, candidate, spec)['directly_comparable'] is True


def test_unknown_and_zero_baselines_cannot_support_regression_decision():
    baseline, candidate = Reader(0), Reader(2)
    candidate.conditions['cache'] = {'status': 'unknown', 'value': None}
    candidate.conditions['source_identity'] = {'status': 'unknown', 'value': None}
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}]})
    assert result['source_content'] == '原始数据内容一致性未验证'
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['relative_delta'] is None
    assert result['metrics'][0]['decision'] == 'indeterminate'
    result = compare(baseline, candidate, {'allowed_changes': ['cache'],
        'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}]})
    assert result['directly_comparable'] is False


def test_verified_source_identity_is_required_for_source_claim():
    baseline, candidate = Reader(1), Reader(1, identity='candidate')
    identity = {'status': 'observed', 'value': {'kind': 'local_files', 'files': [{'sha256': 'one'}]}}
    baseline.conditions['source_identity'] = deepcopy(identity)
    candidate.conditions['source_identity'] = deepcopy(identity)
    spec = {'metrics': [{'metric': 'e2e', 'max_regression_ratio': 0}]}
    assert compare(baseline, candidate, spec)['source_content'] == '已核实固定来源身份'
    candidate.conditions['source_identity']['value']['files'][0]['sha256'] = 'two'
    result = compare(baseline, candidate, spec)
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['decision'] == 'indeterminate'


def test_old_result_without_source_identity_is_not_comparable():
    baseline, candidate = Reader(1), Reader(1, identity='candidate')
    baseline.conditions.pop('source_identity')
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e', 'max_regression_ratio': 0}]})
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['decision'] == 'indeterminate'
