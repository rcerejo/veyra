"""Saved definitions are checked, a plan sent back by the browser is not trusted, and words match figures."""
import copy
import logging
import re
import sqlite3
from contextlib import closing

import pytest

from test_second_domain import BILLS, DEFINITIONS, OK, clinic, data, right  # noqa: F401


def save(ask, **changes):
    current = ask.client.get('/api/context').json()
    keep = ('database', 'fingerprint', 'version', 'terms', 'notes', 'dates', 'mappings', 'metrics', 'dimensions', 'segments')
    return ask.client.post('/api/context', json={k: current[k] for k in keep} | changes)


def metrics(**change):
    listed = copy.deepcopy(DEFINITIONS['metrics'])
    listed[0].update(change)
    return listed


@pytest.mark.parametrize('listed,says', [
    (metrics(table='invoices'), 'invoices'),
    (metrics(column='bill_total'), 'bill_total'),
    (metrics(column='bill_status'), 'numbers'),
    (metrics(date='issued_on'), 'issued_on'),
    (metrics(only=[{'table': 'bills', 'column': 'bill_status', 'keep': 'except', 'values': ['void']}]), 'void'),
    (metrics(only=[{'table': 'bill_payments', 'column': 'paid_on', 'values': ['2026-01-01']}]), 'bill_payments'),
    (metrics(also_called=['collections']), 'collections'),
    ([m for m in DEFINITIONS['metrics'] if m['id'] != 'visits'], 'visits'),
    (metrics(kind='ratio', of='billed', by='visits', table=None, column=None, date=None, only=[]), ''),
])
def test_a_definition_that_does_not_fit_the_data_is_refused(clinic, listed, says):
    before = clinic.client.get('/api/context').json()['metrics']
    refused = save(clinic, metrics=listed)
    assert refused.status_code in (400, 409, 422), refused.text
    assert says in refused.text
    assert clinic.client.get('/api/context').json()['metrics'] == before


def test_one_phrase_cannot_have_two_meanings(clinic):
    term = {'phrase': 'billings', 'table': 'bills', 'column': 'bill_amount', 'value': None}
    refused = save(clinic, terms=[term])
    assert refused.status_code >= 400 and 'billings' in refused.text


def test_saving_other_things_keeps_definitions(clinic):
    assert save(clinic, terms=[{'phrase': 'chums', 'table': 'patients', 'column': None, 'value': None}]).status_code == 200
    kept = clinic.client.get('/api/context').json()
    assert len(kept['metrics']) == len(DEFINITIONS['metrics']) and len(kept['dimensions']) == 3 and len(kept['segments']) == 1


def test_a_changed_definition_changes_the_answer(clinic):
    first = clinic('Billings in 2025')
    assert save(clinic, metrics=metrics(only=[])).status_code == 200
    second = clinic('Billings in 2025')
    assert right(first, clinic.truth(f"SELECT SUM(bill_amount) FROM bills b WHERE {OK} AND billed_on LIKE '2025%'"))
    assert right(second, clinic.truth("SELECT SUM(bill_amount) FROM bills WHERE billed_on LIKE '2025%'"))


# ---------------------------------------------------------------- state that comes back from the browser

def test_state_from_another_database_or_schema_is_not_continued(clinic):
    state = clinic('Billings by specialty in 2025')['conversation']
    for change in ({'database': 'other.db'}, {'fingerprint': '0' * 64}):
        body = clinic('only Harbour', state | change)
        assert body.get('status') == 'clarification_required'


@pytest.mark.parametrize('damage', [
    lambda p: p.update(metrics=['nothing']),
    lambda p: p['splits'][0].update(columns=['sqlite_master.sql']),
    lambda p: p['splits'][0].update(columns=['doctors.specialty" UNION SELECT 1 --']),
    lambda p: p.update(local=[{'id': 'x', 'name': 'xx', 'kind': 'sum', 'table': 'secrets', 'column': 'key'}], metrics=['x']),
    lambda p: p.update(filters=[{'name': 'Site', 'columns': ['sites.nothing'], 'values': ['x']}]),
    lambda p: p.update(related=[{'entity': 'patients', 'table': 'nothing', 'label': 'x'}]),
    lambda p: p.update(sql='SELECT 1'),
])
def test_a_damaged_plan_never_runs(clinic, damage):
    state = clinic('Billings by specialty in 2025')['conversation']
    damage(state['analysis'])
    response = clinic.client.post('/api/query', json={'question': 'and in 2026?', 'conversation': state})
    assert response.status_code in (200, 422), response.text
    assert 'rows' not in response.json()


def test_a_quoted_value_in_a_plan_stays_a_value(clinic):
    state = clinic('Billings by specialty in 2025')['conversation']
    state['analysis']['filters'] = [{'name': 'Site', 'columns': ['sites.site_name'], 'values': ["x' OR 1=1 --"]}]
    body = clinic('and in 2026?', state)
    assert body['rows'] == [] and "'x'' OR 1=1 --'" in body['sql']


def test_a_plan_cannot_redefine_a_saved_metric(clinic):
    state = clinic('Billings in 2025')['conversation']
    state['analysis']['local'] = [{'id': 'billed', 'name': 'Billed amount', 'kind': 'count', 'table': 'visits', 'date': 'visit_date'}]
    body = clinic('and in 2026?', state)
    assert 'rows' not in body or right(body, clinic.truth(f"SELECT SUM(bill_amount) FROM bills b WHERE {OK} AND billed_on LIKE '2026%'"))


def test_saved_row_filters_hold_through_a_conversation(clinic):
    current = clinic.client.get('/api/context').json()
    role = next(r for r in current['roles'] if r['role'] == 'users')
    saved = save(clinic, mappings=[{'role': role['role'], 'table': 'patients', 'columns': {'user_id': 'patient_id', 'signup_date': 'registered_on'}, 'filters': [{'column': 'insurer', 'keep': 'only', 'values': ['Bupa']}]}])
    assert saved.status_code == 200, saved.text
    state = None
    for question, day in (('Billings in 2025', "billed_on LIKE '2025%'"), ('and in 2026?', "billed_on LIKE '2026%'")):
        body = clinic(question, state)
        state = body['conversation']
        assert body['filters_applied'] and 'insurer' not in body['answer'] and right(body, clinic.truth(f"SELECT SUM(bill_amount) {BILLS} WHERE {OK} AND insurer='Bupa' AND {day}")), body


def test_saved_row_filters_hold_when_split_and_for_things_with_none(clinic):
    current = clinic.client.get('/api/context').json()
    saved = save(clinic, mappings=[{'role': 'users', 'table': 'patients', 'columns': {'user_id': 'patient_id', 'signup_date': 'registered_on'}, 'filters': [{'column': 'patient_name', 'keep': 'except', 'values': ['Patient 001', 'Patient 002']}]}])
    assert saved.status_code == 200, (saved.text, current['roles'])
    out = "p.patient_name NOT IN ('Patient 001','Patient 002')"
    assert right(clinic('Billings by insurer in 2025'), clinic.truth(f"SELECT insurer,SUM(bill_amount) {BILLS} WHERE {OK} AND {out} AND billed_on LIKE '2025%' GROUP BY 1"))
    assert right(clinic('No-show rate in 2025'), clinic.truth(f"SELECT 100.0*SUM(outcome='no-show')/COUNT(*) FROM visits JOIN patients p USING(patient_id) WHERE {out} AND visit_date LIKE '2025%'"))
    everything = clinic.client.post('/api/query', json={'question': 'Billings in 2025', 'apply_filters': False}).json()
    assert right(everything, clinic.truth(f"SELECT SUM(bill_amount) FROM bills b WHERE {OK} AND billed_on LIKE '2025%'"))


# ---------------------------------------------------------------- readings that were once wrong without saying so

ONCE_WRONG = [
    ('what % of patients are Bupa', "SELECT 100.0*SUM(insurer='Bupa')/COUNT(*) FROM patients"),
    ('collected amount for bills billed in March 2026', "SELECT SUM(paid_amount) FROM bill_payments JOIN bills USING(bill_id) WHERE billed_on LIKE '2026-03%'"),
    ('Which specialty gets the most visits', "SELECT specialty,COUNT(*) FROM visits JOIN doctors USING(doctor_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('visits in the last 7 days', "SELECT COUNT(*) FROM visits WHERE visit_date>='2026-05-13' AND visit_date<'2026-05-20'"),
    ('How many patients had exactly 1 visit', 'SELECT COUNT(*) FROM (SELECT 1 FROM visits GROUP BY patient_id HAVING COUNT(*)=1)'),
    ('Billings by month from January 2026', f"SELECT substr(billed_on,1,7),SUM(bill_amount) FROM bills b WHERE {OK} AND billed_on>='2026-01-01' GROUP BY 1"),
    ('Billings vs collections by month in 2026', None),
]


@pytest.mark.parametrize('question,sql', ONCE_WRONG)
def test_readings_that_were_once_wrong(clinic, question, sql):
    body = clinic(question)
    if sql is None:
        a = dict(clinic.truth(f"SELECT substr(billed_on,1,7),SUM(bill_amount) FROM bills b WHERE {OK} AND billed_on LIKE '2026%' GROUP BY 1"))
        b = dict(clinic.truth("SELECT substr(paid_on,1,7),SUM(paid_amount) FROM bill_payments WHERE paid_on LIKE '2026%' GROUP BY 1"))
        assert right(body, [(m, a.get(m), b.get(m)) for m in sorted(a.keys() | b.keys())])
    else:
        assert right(body, clinic.truth(sql)), (body.get('message'), body.get('sql'), body.get('rows', [])[:3])


@pytest.mark.parametrize('question,says', [
    ('billed amount for visits in March 2026', 'date of the visits or of the bills'),
    ('collected amount from active patients in 2026', 'two measures'),
    ('Are billings up or down versus last month', 'Say which period'),
    ('Billings in the last 0 days', ''),
    ('Billings from Atlantis', 'atlantis'),
    ('Which site has the best refund rate', ''),
    ('Billings in January', 'Which year'),
    ('Billings by nothing', 'nothing'),
])
def test_what_is_unclear_is_asked_not_assumed(clinic, question, says):
    body = clinic(question)
    assert body.get('status') == 'clarification_required', (body.get('answer'), body.get('sql'))
    assert says in body['message']


# ---------------------------------------------------------------- the sentence

@pytest.mark.parametrize('question', ['Billings by specialty in 2025', 'No-show rate this year vs last year', 'Top 3 doctors by billed amount', 'Billings in 2025', 'What share of visits were cancelled?',
    'Cumulative billings by month in 2025', 'Average monthly billings in 2025', 'Visits by day of the week', 'Billings by site this year vs last year', 'How many patients had more than 10 visits?'])
def test_every_figure_in_the_answer_comes_from_the_result(clinic, question):
    body = clinic(question)
    text = re.sub(r'\d{4}(?:-\d{2})+(?:-\d{2})?|\bQ\d \d{4}|\b20\d\d\b', ' ', body['answer'])
    cells = [abs(v) for r in body['rows'] for v in r.values() if isinstance(v, (int, float))]
    asked = {float(n) for n in re.findall(r'\d+', question)}
    for figure in re.findall(r'\d[\d,]*(?:\.\d+)?', text):
        value = float(figure.replace(',', ''))
        assert value in asked or any(abs(value - c) < .0051 for c in cells), (figure, body['answer'])
    assert not re.search(r'because|due to|caused|driven', body['answer'])
    assert body['definitions'] and body['scope'][0].startswith('Period: ')


def test_an_unfinished_period_is_said(clinic):
    body = clinic('No-show rate by month this year')
    assert 'is not over' in body['explanation'] and '2026-05 is not over and is left out' in body['answer']


def test_nothing_found_is_not_reported_as_zero(clinic):
    body = clinic('Billings in 2019')
    assert 'nothing was recorded, which is not the same as zero' in body['answer']


def test_a_tie_at_the_cut_off_is_said(clinic):
    with closing(sqlite3.connect(clinic.path)) as db:
        db.execute('DELETE FROM visits WHERE visit_id NOT IN (SELECT MIN(visit_id) FROM visits GROUP BY doctor_id)')
        db.commit()
    assert 'tie at the cut-off' in clinic('Top 3 doctors by visits')['explanation']


def test_the_log_says_what_happened_but_not_what_was_asked(clinic, caplog, monkeypatch):
    monkeypatch.setattr(logging.getLogger('veyra'), 'propagate', True)
    caplog.set_level('INFO', logger='veyra.questions')
    clinic('Billings for Bupa in 2025')
    clinic('How are we doing?')
    lines = [r.getMessage() for r in caplog.records if r.name == 'veyra.questions']
    assert lines[0].startswith('outcome=answered route=semantic definitions=') and lines[1].startswith('outcome=unclear')
    assert not re.search('bupa|doing', ' '.join(lines), re.I)
