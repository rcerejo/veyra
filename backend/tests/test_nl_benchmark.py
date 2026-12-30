"""The benchmark has to be trustworthy itself: reproducible references and a scorer that can say no."""
import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'benchmarks'))
import run_benchmark as bench  # noqa: E402

CASES = bench.load(bench.SPLITS)
ANSWERS = [c for c in CASES if c['behavior'] == 'answer']


def reply(case, want=None, sql=None):
    rows = [{f'c{i}': v for i, v in enumerate(r)} for r in (case['expected'] if want is None else want)]
    return {'sql': sql or case['reference_sql'], 'rows': rows, 'columns': [f'c{i}' for i in range(len(case['expected'][0]))], 'interpretations': [], 'explanation': ''}


def test_committed_cases_are_what_the_reference_sql_produces():
    done = subprocess.run([sys.executable, str(ROOT / 'benchmarks/ground_truth/build_cases.py'), '--check'], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_distribution_splits_and_annotations():
    assert len(CASES) == 300 and len({c['id'] for c in CASES}) == 300
    count = lambda key: {v: sum(c[key] == v for c in CASES) for v in dict.fromkeys(c[key] for c in CASES)}
    assert count('category') == dict(simple=35, joins=35, metrics=45, temporal=35, conversation=40, ambiguous=30, complex=30, edge=30, unsupported=20)
    assert count('split') == dict(development=180, validation=60, test=60)
    talks = {}
    for c in CASES:
        if c['conversation']:
            talks.setdefault(c['conversation'], set()).add(c['split'])
    assert all(len(s) == 1 for s in talks.values())  # No conversation is spread over two splits.


def test_nothing_in_the_ground_truth_uses_veyra():
    for file in (ROOT / 'benchmarks/ground_truth').glob('*.py'):
        assert 'import app' not in file.read_text() and 'from app' not in file.read_text(), file


@pytest.mark.parametrize('case', ANSWERS, ids=lambda c: c['id'])
def test_the_scorer_accepts_the_reference_and_rejects_changes(case):
    assert bench.matches(case, reply(case)['columns'], reply(case)['rows'])
    if case['expected'] == [[None]]:
        assert not bench.matches(case, ['c0'], [{'c0': 12345}])
        return
    changed = copy.deepcopy(case['expected'])
    for row in changed:
        for i, v in enumerate(row):
            row[i] = v * 1.01 + 1 if isinstance(v, (int, float)) else f'other {v}'
    assert not bench.matches(case, reply(case)['columns'], reply(case, changed)['rows'])
    if len(case['expected']) > 1 and not case['match'].get('prefix'):
        assert not bench.matches(case, reply(case)['columns'], reply(case, case['expected'][:-1])['rows'])


def test_declining_answering_and_inventing_are_told_apart():
    ask = next(c for c in CASES if c['behavior'] == 'clarify')
    figure = {**reply(ANSWERS[0]), 'answer': None}
    assert bench.score(ask, 200, {'message': 'x'})['correct'] and not bench.score(ask, 200, figure)['correct']
    assert bench.score(ask, 200, figure)['failure'] == 'Failure to clarify' and bench.score(ask, 200, figure)['unsupported_claim']
    plain = next(c for c in ANSWERS if not c['may_decline'])
    assert bench.score(plain, 200, {'message': 'x'})['failure'] == 'Incorrect refusal'
    good = bench.score(ANSWERS[0], 200, {**figure, 'answer': f"There are {ANSWERS[0]['expected'][0][0]} customers."})
    assert good['faithful'] and good['states_result']
    assert not bench.score(ANSWERS[0], 200, {**figure, 'answer': 'There are 871 customers.'})['faithful']
    assert not bench.score(ANSWERS[0], 200, {**figure, 'answer': 'This is because of marketing.'})['faithful']
