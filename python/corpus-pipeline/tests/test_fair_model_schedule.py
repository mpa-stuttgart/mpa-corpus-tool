from mpa_corpus.scheduler import _fair_candidates


def candidate(key, model='deep', failures=0):
    return {'node': {'step_key': key}, 'model': model, 'failures': failures}


def test_waiting_analysis_gets_a_slice_before_more_descriptions():
    describe, analyze = candidate('describe'), candidate('analyze')
    state = {'describe': 95, 'analyze': 0}
    assert _fair_candidates([describe, analyze], state, 100, 60) == [analyze, describe]


def test_fairness_preserves_failure_backoff_and_default_order():
    describe, failing = candidate('describe'), candidate('failing', failures=1)
    state = {'describe': 95, 'failing': 0}
    assert _fair_candidates([describe, failing], state, 100, 60) == [describe, failing]
    assert _fair_candidates([describe, failing], state, 100, 0) == [describe, failing]


def test_newly_eligible_work_waits_before_taking_priority_and_retired_keys_are_pruned():
    state = {'old': 0}
    first = candidate('new')
    assert _fair_candidates([first], state, 100, 60) == [first]
    assert state == {'new': 100}
