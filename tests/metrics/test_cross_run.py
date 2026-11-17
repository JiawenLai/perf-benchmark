from copy import deepcopy

import pytest

from perf_benchmark.plugins.metrics.standard.comparison import compare


class Reader:
    def __init__(self, value, *, identity='r', valid=True, cache_states=(), cache_warmups=()):
        self.value, self.identity, self.valid = value, identity, valid
        self.cache_states = cache_states
        self.cache_warmups = cache_warmups
        self.conditions: dict = {'model': {'status': 'observed', 'value': 'model'},
            'cache': {'status': 'declared', 'value': 'reset'},
            'source_identity': {'status': 'observed', 'value': {'revision': 'a' * 40}}}
    def run_ids(self): return (self.identity,)
    def measurements(self, *args, **kwargs): return {'evidence': {'conditions': deepcopy(self.conditions)}}
    def trials(self, *args):
        trial = {'trial_id': 't', 'status': 'succeeded', 'validity': {'execution_status': 'succeeded', 'status': 'pass' if self.valid else 'indeterminate'},
                 'parameters': {'request_parameters': {}}, 'load_profile': {'target_concurrency': 1}}
        if not self.cache_warmups:
            return tuple({**trial, 'trial_id': f't-{index}', 'metadata': {'preparation': {'cache_state': state}}}
                         for index, state in enumerate(self.cache_states)) if self.cache_states else (trial,)
        return tuple({**trial, 'trial_id': f't-{index}', 'metadata': {'preparation': {'cache_warmup': warmup}}}
                     for index, warmup in enumerate(self.cache_warmups))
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


@pytest.mark.parametrize('mode', ['salt', 'first_turn_prefix'])
@pytest.mark.parametrize('outcome,status', [('sent', 'observed'), ('attempted', 'unknown')])
def test_preparation_isolation_mode_keeps_backend_unverified(mode, outcome, status):
    state = f'{mode}_{outcome}_backend_unverified'
    baseline = Reader(1, cache_states=(state,))
    candidate = Reader(2, identity='candidate', cache_states=(state,))
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}]})
    conditions = {row['condition']: row for row in result['conditions']}
    assert conditions['cache_isolation']['baseline'] == {'status': status, 'value': [mode]}
    assert conditions['cache_isolation']['candidate'] == {'status': status, 'value': [mode]}
    assert conditions['backend_cache_isolation']['baseline'] == {'status': 'unknown', 'value': None}
    assert conditions['backend_cache_isolation']['verified'] is False
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['decision'] == 'indeterminate'


def test_allowing_isolation_mode_change_does_not_certify_backend_cache():
    baseline = Reader(1, cache_states=('salt_sent_backend_unverified',))
    candidate = Reader(2, identity='candidate', cache_states=('first_turn_prefix_sent_backend_unverified',))
    result = compare(baseline, candidate, {
        'allowed_changes': ['cache_isolation', 'backend_cache_isolation'],
        'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}],
    })
    conditions = {row['condition']: row for row in result['conditions']}
    assert conditions['cache_isolation']['changed'] is True
    assert conditions['cache_isolation']['allowed_change'] is True
    assert conditions['cache_isolation']['baseline']['value'] == ['salt']
    assert conditions['cache_isolation']['candidate']['value'] == ['first_turn_prefix']
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['decision'] == 'indeterminate'


def test_partial_preparation_does_not_claim_every_selected_trial_sent_isolation():
    states = ('first_turn_prefix_sent_backend_unverified', 'not_sent')
    baseline = Reader(1, cache_states=states)
    candidate = Reader(2, identity='candidate', cache_states=states)
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}]})
    conditions = {row['condition']: row for row in result['conditions']}
    assert conditions['cache_isolation']['baseline']['status'] == 'unknown'
    assert conditions['backend_cache_isolation']['verified'] is False
    assert result['directly_comparable'] is False


def _cache_warmup(**updates):
    return {**{'source': 'token_prefix', 'status': 'completed', 'selected_sessions': 8,
               'planned_requests': 2, 'attempted_requests': 2, 'succeeded_requests': 2,
               'prefix_tokens': 256, 'target_scope': 'initial_cycle_0',
               'input_count': 2, 'output_policy': 'one_token', 'routing_mode': 'shared_endpoint',
               'repeats': 1, 'concurrency': 1, 'request_limit': 10000,
               'dispatch_order': 'repeat_input_destination', 'destinations': [],
               'input_evidence': 'raw_token_prefix_preserved', 'backend_verification': 'unverified',
               'failure_reason': None}, **updates}


def test_cache_warmup_change_requires_permission_and_backend_remains_unknown():
    baseline, candidate = Reader(1), Reader(2, cache_warmups=(_cache_warmup(),))
    candidate.conditions['cache_warmup_policy'] = {'status': 'declared', 'value': 'ignored'}
    spec = {'metrics': [{'metric': 'e2e', 'max_regression_ratio': .1}]}
    result = compare(baseline, candidate, spec)
    policy = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert policy['changed'] and not policy['allowed_change']
    assert policy['baseline'] == {'status': 'observed', 'value': [{'status': 'disabled'}]}
    assert policy['candidate'] == {'status': 'observed', 'value': [{
        'source': 'token_prefix', 'status': 'completed', 'selected_sessions': 8,
        'planned_requests': 2, 'attempted_requests': 2, 'succeeded_requests': 2,
        'prefix_tokens': 256, 'max_output_tokens': None, 'target_scope': 'initial_cycle_0',
        'input_count': 2, 'output_policy': 'one_token', 'routing_mode': 'shared_endpoint',
        'repeats': 1, 'concurrency': 1, 'request_limit': 10000,
        'dispatch_order': 'repeat_input_destination', 'destinations': [],
        'routing_fingerprint': None,
    }]}
    spec['allowed_changes'] = ['cache_warmup_policy', 'backend_cache_isolation']
    result = compare(baseline, candidate, spec)
    conditions = {row['condition']: row for row in result['conditions']}
    assert conditions['cache_warmup_policy']['allowed_change'] is True
    assert conditions['backend_cache_isolation']['candidate']['status'] == 'unknown'
    assert result['directly_comparable'] is False
    assert result['metrics'][0]['decision'] == 'indeterminate'


@pytest.mark.parametrize('status', ['failed', 'cancelled', 'not_started'])
def test_incomplete_cache_warmup_is_unknown_with_partial_counts(status):
    before_plan = status == 'not_started'
    warmup = _cache_warmup(status=status, selected_sessions=None if before_plan else 8,
                           planned_requests=None if before_plan else 2,
                           attempted_requests=0 if before_plan else 2, succeeded_requests=0 if before_plan else 1)
    reader = Reader(1, cache_warmups=(warmup,))
    result = compare(reader, reader, {'allowed_changes': ['cache_warmup_policy'],
                                      'metrics': [{'metric': 'e2e', 'max_regression_ratio': 0}]})
    policy = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert policy['baseline']['status'] == 'unknown'
    observed = policy['baseline']['value'][0]
    assert observed['status'] == status
    assert observed['planned_requests'] == warmup['planned_requests']
    assert observed['succeeded_requests'] == warmup['succeeded_requests']
    assert result['metrics'][0]['decision'] == 'indeterminate'


def test_mixed_trial_cache_warmup_policies_are_preserved_and_selected_individually():
    reader = Reader(1, cache_warmups=(_cache_warmup(), _cache_warmup(source='first_turns', prefix_tokens=None), None))
    spec = {'metrics': [{'metric': 'e2e'}]}
    result = compare(reader, reader, spec)
    policy = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert policy['baseline']['status'] == 'unknown'
    assert [value.get('source') for value in policy['baseline']['value']] == ['token_prefix', 'first_turns', None]
    result = compare(reader, reader, {**spec, 'baseline_trial': 't-0', 'candidate_trial': 't-2'})
    policy = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert policy['baseline']['status'] == 'observed'
    assert policy['baseline']['value'][0]['source'] == 'token_prefix'
    assert policy['candidate']['value'] == [{'status': 'disabled'}]


def test_warmup_comparison_tracks_routing_policy_but_not_preparation_costs():
    policy = _cache_warmup(input_count=2, output_policy='preserve', repeats=2, concurrency=2,
                          request_limit=100, routing_mode='explicit_destinations',
                          dispatch_order='repeat_input_destination', destinations=[{
                              'name': 'worker-a', 'replica': 'rank-0', 'planned_requests': 4,
                              'attempted_requests': 4, 'succeeded_requests': 4, 'covered_inputs': 2,
                          }])
    baseline = Reader(1, cache_warmups=({**policy, 'duration_ms': 20},))
    candidate = Reader(1, cache_warmups=({**policy, 'duration_ms': 40,
        'usage': {'input_tokens': 100}, 'formal_start_delay_ms': 10},))
    spec = {'metrics': [{'metric': 'e2e'}]}
    result = compare(baseline, candidate, spec)
    condition = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert condition['changed'] is False
    value = condition['candidate']['value'][0]
    assert value['repeats'] == 2 and value['output_policy'] == 'preserve'
    assert 'duration_ms' not in value and 'usage' not in value
    assert value['destinations'] == [{'name': 'worker-a', 'replica': 'rank-0', 'planned_requests': 4}]
    changed = Reader(1, cache_warmups=({**policy, 'destinations': [{
        **policy['destinations'][0], 'replica': 'rank-1'}]},))
    result = compare(baseline, changed, spec)
    condition = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert condition['changed'] is True


def test_changed_endpoint_fingerprint_changes_warmup_condition():
    baseline = Reader(1, cache_warmups=(_cache_warmup(routing_fingerprint='a' * 64),))
    candidate = Reader(1, cache_warmups=(_cache_warmup(routing_fingerprint='b' * 64),))
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e'}]})
    condition = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert condition['changed'] is True


def test_changed_dataset_warmup_output_limit_is_a_different_condition():
    policy = _cache_warmup(source='dataset', prefix_tokens=None, output_policy='limited')
    baseline = Reader(1, cache_warmups=({**policy, 'max_output_tokens': 1},))
    candidate = Reader(1, cache_warmups=({**policy, 'max_output_tokens': 16},))
    result = compare(baseline, candidate, {'metrics': [{'metric': 'e2e'}]})
    condition = next(row for row in result['conditions'] if row['condition'] == 'cache_warmup_policy')
    assert condition['changed'] is True
    assert condition['baseline']['value'][0]['max_output_tokens'] == 1
    assert condition['candidate']['value'][0]['max_output_tokens'] == 16
