from copy import deepcopy

from perf_benchmark.plugins.metrics.standard.comparison import compare


class Reader:
    def __init__(self, value, *, identity='r', valid=True):
        self.value, self.identity, self.valid = value, identity, valid
        self.conditions: dict = {'model': {'status': 'observed', 'value': 'model'}, 'cache': {'status': 'declared', 'value': 'reset'}}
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
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}]})
    assert result['source_content'] == '原始数据内容一致性未验证'
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['relative_delta'] is None
    assert result['metrics'][0]['decision'] == 'indeterminate'
