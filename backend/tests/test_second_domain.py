"""The same reading and planning on a clinic, which shares no table, column or word with the benchmark.

Every expected figure comes from SQL written by hand here, never from Veyra.
"""
from contextlib import closing
import random
import sqlite3
from datetime import date, timedelta

import pytest

from app.core.config import get_settings

TODAY = date(2026, 5, 20)


def build(path):
    r = random.Random(11)
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
        CREATE TABLE sites(site_id INTEGER PRIMARY KEY, site_name TEXT, county TEXT);
        CREATE TABLE doctors(doctor_id INTEGER PRIMARY KEY, doctor_name TEXT, specialty TEXT, site_id INTEGER REFERENCES sites);
        CREATE TABLE patients(patient_id INTEGER PRIMARY KEY, patient_name TEXT, insurer TEXT, registered_on TEXT);
        CREATE TABLE visits(visit_id INTEGER PRIMARY KEY, patient_id INTEGER REFERENCES patients, doctor_id INTEGER REFERENCES doctors,
          visit_date TEXT, outcome TEXT, minutes INTEGER);
        CREATE TABLE bills(bill_id INTEGER PRIMARY KEY, visit_id INTEGER REFERENCES visits, billed_on TEXT, bill_amount REAL, bill_status TEXT);
        CREATE TABLE bill_payments(payment_id INTEGER PRIMARY KEY, bill_id INTEGER REFERENCES bills, paid_on TEXT, paid_amount REAL);
        ''')
        sites = [('Harbour', 'Kent'), ('Mill Lane', 'Kent'), ('Oakfield', 'Surrey')]
        db.executemany('INSERT INTO sites VALUES(?,?,?)', [(i + 1, *s) for i, s in enumerate(sites)])
        kinds = ['Cardiology', 'Dermatology', 'Pediatrics']
        db.executemany('INSERT INTO doctors VALUES(?,?,?,?)', [(i + 1, f'Dr {n}', kinds[i % 3], i % 3 + 1 if i != 5 else 1) for i, n in enumerate(['Abbott', 'Baker', 'Chen', 'Dube', 'Evans', 'Farah', 'Gold'])])
        start = date(2024, 11, 1)
        for p in range(1, 241):
            joined = start + timedelta(days=r.randrange(540))
            db.execute('INSERT INTO patients VALUES(?,?,?,?)', (p, f'Patient {p:03}', r.choice(['Bupa', 'Aviva', 'Self-pay', None]), joined.isoformat()))
        visit = bill = payment = 0
        for _ in range(1500):
            p, day = r.randrange(1, 221), start + timedelta(days=r.randrange(565))
            visit += 1
            outcome = r.choices(['attended', 'no-show', 'cancelled'], [80, 12, 8])[0]
            db.execute('INSERT INTO visits VALUES(?,?,?,?,?,?)', (visit, p, r.randrange(1, 8), day.isoformat(), outcome, r.randrange(10, 60) if outcome == 'attended' else None))
            if outcome == 'attended' and r.random() < .9:
                bill += 1
                amount = round(r.uniform(40, 900), 2)
                status = r.choices(['issued', 'voided'], [93, 7])[0]
                billed = day + timedelta(days=r.randrange(12))
                db.execute('INSERT INTO bills VALUES(?,?,?,?,?)', (bill, visit, billed.isoformat(), amount, status))
                if status == 'issued' and r.random() < .8:
                    for part in range(r.choice([1, 1, 2])):
                        payment += 1
                        db.execute('INSERT INTO bill_payments VALUES(?,?,?,?)', (payment, bill, (billed + timedelta(days=r.randrange(5, 60))).isoformat(), round(amount * r.uniform(.3, .5), 2)))
        db.commit()


DEFINITIONS = {
    'metrics': [
        {'id': 'billed', 'name': 'Billed amount', 'also_called': ['billings', 'gross billings'], 'kind': 'sum', 'unit': 'currency', 'table': 'bills', 'column': 'bill_amount', 'date': 'billed_on',
         'only': [{'table': 'bills', 'column': 'bill_status', 'keep': 'except', 'values': ['voided']}], 'description': 'Bills issued, by billing date. Voided bills are left out.'},
        {'id': 'collected', 'name': 'Collected amount', 'also_called': ['collections', 'cash collected'], 'kind': 'sum', 'unit': 'currency', 'table': 'bill_payments', 'column': 'paid_amount', 'date': 'paid_on', 'description': 'Money received, by payment date.'},
        {'id': 'outstanding', 'name': 'Outstanding balance', 'also_called': ['unpaid balance'], 'kind': 'difference', 'unit': 'currency', 'of': 'billed', 'minus': 'collected', 'description': 'Billed amount less collected amount.'},
        {'id': 'visits', 'name': 'Visits', 'also_called': ['appointments', 'number of visits'], 'kind': 'count', 'table': 'visits', 'date': 'visit_date', 'description': 'Every booked visit, whatever its outcome.'},
        {'id': 'missed', 'name': 'Missed visits', 'also_called': ['no-shows', 'no shows'], 'kind': 'count', 'table': 'visits', 'date': 'visit_date', 'only': [{'table': 'visits', 'column': 'outcome', 'values': ['no-show']}], 'description': 'Visits the patient did not come to.'},
        {'id': 'no_show_rate', 'name': 'No-show rate', 'also_called': ['missed visit rate'], 'kind': 'ratio', 'unit': 'percent', 'of': 'missed', 'by': 'visits', 'description': 'Missed visits as a percentage of all booked visits.'},
        {'id': 'active_patients', 'name': 'Active patients', 'also_called': ['patients seen'], 'kind': 'count_distinct', 'table': 'visits', 'column': 'patient_id', 'date': 'visit_date', 'only': [{'table': 'visits', 'column': 'outcome', 'values': ['attended']}], 'description': 'Different patients with an attended visit.'},
        {'id': 'average_bill', 'name': 'Average bill', 'also_called': ['average bill value'], 'kind': 'average', 'unit': 'currency', 'table': 'bills', 'column': 'bill_amount', 'date': 'billed_on', 'only': [{'table': 'bills', 'column': 'bill_status', 'keep': 'except', 'values': ['voided']}], 'description': 'Billed amount per bill, without voided bills.'},
    ],
    'dimensions': [
        {'name': 'Specialty', 'also_called': ['department'], 'columns': ['doctors.specialty']},
        {'name': 'Site', 'also_called': ['location', 'clinic'], 'columns': ['sites.site_name']},
        {'name': 'Insurer', 'also_called': ['payer'], 'columns': ['patients.insurer']},
    ],
    'segments': [{'name': 'Insured patients', 'also_called': ['insured'], 'dimension': 'Insurer', 'values': ['Bupa', 'Aviva']}],
}

OK = "b.bill_status<>'voided'"
BILLS = 'FROM bills b JOIN visits v USING(visit_id) JOIN doctors d USING(doctor_id) JOIN sites s ON s.site_id=d.site_id JOIN patients p USING(patient_id)'
VISITS = 'FROM visits v JOIN doctors d USING(doctor_id) JOIN sites s ON s.site_id=d.site_id JOIN patients p USING(patient_id)'
PAID = 'FROM bill_payments x JOIN bills b USING(bill_id) JOIN visits v USING(visit_id) JOIN doctors d USING(doctor_id) JOIN sites s ON s.site_id=d.site_id JOIN patients p USING(patient_id)'

# (question, reference SQL). The reference holds the labels and figures that must appear.
ANSWERS = [
    ('What were our billings in March 2026?', f"SELECT SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on LIKE '2026-03%'"),
    ('How much cash did we collect last month?', "SELECT SUM(paid_amount) FROM bill_payments WHERE paid_on LIKE '2026-04%'"),
    ('Cash collected in Q1 2026', "SELECT SUM(paid_amount) FROM bill_payments WHERE paid_on>='2026-01-01' AND paid_on<'2026-04-01'"),
    ('What is the outstanding balance?', f"SELECT (SELECT SUM(bill_amount) FROM bills b WHERE {OK})-(SELECT SUM(paid_amount) FROM bill_payments)"),
    ('Show appointments by specialty in 2026', f"SELECT specialty,COUNT(*) {VISITS} WHERE visit_date LIKE '2026%' GROUP BY 1"),
    ('Which department has the highest no-show rate?', f"SELECT specialty,100.0*SUM(outcome='no-show')/COUNT(*) {VISITS} GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('No-show rate by month this year', f"SELECT substr(visit_date,1,7),100.0*SUM(outcome='no-show')/COUNT(*) FROM visits WHERE visit_date LIKE '2026%' GROUP BY 1"),
    ('Active patients in the last 90 days', "SELECT COUNT(DISTINCT patient_id) FROM visits WHERE outcome='attended' AND visit_date>=date('2026-05-20','-90 day') AND visit_date<'2026-05-20'"),
    ('Average bill by site', f'SELECT site_name,AVG(bill_amount) {BILLS} WHERE {OK} GROUP BY 1'),
    ('How do billings for Bupa compare with Aviva this year?', f"SELECT insurer,SUM(bill_amount) {BILLS} WHERE {OK} AND insurer IN('Bupa','Aviva') AND billed_on LIKE '2026%' GROUP BY 1"),
    ('Billings for insured patients in Kent', f"SELECT SUM(bill_amount) {BILLS} WHERE {OK} AND insurer IN('Bupa','Aviva') AND county='Kent'"),
    ('Top 3 doctors by billed amount in 2025', f"SELECT doctor_name,d.doctor_id,SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on LIKE '2025%' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 3"),
    ('Which doctor missed the most?', None),
    ('What share of visits were cancelled?', "SELECT 100.0*SUM(outcome='cancelled')/COUNT(*) FROM visits"),
    ('What percentage of billings came from Cardiology in 2026?', f"SELECT 100.0*SUM(CASE WHEN specialty='Cardiology' THEN bill_amount ELSE 0 END)/SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on LIKE '2026%'"),
    ('How many new patients registered in January 2026?', "SELECT COUNT(*) FROM patients WHERE registered_on LIKE '2026-01%'"),
    ('How many patients have never had a visit?', 'SELECT COUNT(*) FROM patients WHERE patient_id NOT IN (SELECT patient_id FROM visits)'),
    ('How many patients had more than 10 visits?', 'SELECT COUNT(*) FROM (SELECT 1 FROM visits GROUP BY patient_id HAVING COUNT(*)>10)'),
    ('Billings vs collections by month in 2026', None),
    ('Compare billings this quarter with last quarter', f"SELECT SUM(CASE WHEN billed_on>='2026-04-01' AND billed_on<'2026-07-01' THEN bill_amount END),SUM(CASE WHEN billed_on>='2026-01-01' AND billed_on<'2026-04-01' THEN bill_amount END) FROM bills b WHERE {OK}"),
    ('Which clinic grew billings the most between Q4 2025 and Q1 2026?', f"SELECT site_name,SUM(CASE WHEN billed_on>='2026-01-01' THEN bill_amount ELSE -bill_amount END) {BILLS} WHERE {OK} AND billed_on>='2025-10-01' AND billed_on<'2026-04-01' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('Collections year to date', "SELECT SUM(paid_amount) FROM bill_payments WHERE paid_on>='2026-01-01' AND paid_on<'2026-05-21'"),
    ('Average number of minutes per visit', 'SELECT AVG(minutes) FROM visits'),
    ('Total bills issued in 2025', "SELECT COUNT(*) FROM bills WHERE billed_on LIKE '2025%' AND bill_status='issued'"),
    ('How many no-shows did Mill Lane have last month?', f"SELECT COUNT(*) {VISITS} WHERE outcome='no-show' AND site_name='Mill Lane' AND visit_date LIKE '2026-04%'"),
    ('What was the busiest month for appointments in 2025?', "SELECT substr(visit_date,1,7),COUNT(*) FROM visits WHERE visit_date LIKE '2025%' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('How many visits were there on weekends?', None),
    ('Visits by day of the week', None),
    ('How many patients without an insurer do we have?', 'SELECT COUNT(*) FROM patients WHERE insurer IS NULL'),
    ('Payments on bills issued in 2025', None),
    ('How many payments were for bills billed in 2025?', "SELECT COUNT(*) FROM bill_payments x JOIN bills b USING(bill_id) WHERE billed_on LIKE '2025%'"),
    ('How many bills are for visits that took place in December 2025?', "SELECT COUNT(*) FROM bills b JOIN visits v USING(visit_id) WHERE visit_date LIKE '2025-12%'"),
    ('How many bills are still voided?', "SELECT COUNT(*) FROM bills WHERE bill_status='voided'"),
    ('How many patients had a visit cancelled?', "SELECT COUNT(DISTINCT patient_id) FROM visits WHERE outcome='cancelled'"),
    ('What is the average payment amount?', 'SELECT AVG(paid_amount) FROM bill_payments'),
    ('How much was billed in January and February 2026?', f"SELECT SUM(bill_amount) FROM bills b WHERE {OK} AND billed_on>='2026-01-01' AND billed_on<'2026-03-01'"),
    ('How many visits had 30 minutes?', 'SELECT COUNT(*) FROM visits WHERE minutes=30'),
]

DECLINED = [
    'Why did billings fall in April?', 'Will collections grow next month?', 'Which doctor should we let go?', 'What is our profit margin?', 'Billings by weather', 'Show patient satisfaction by site',
    'Who are our best doctors?', 'Delete all voided bills', 'How many nurses do we have?',
]

CONVERSATIONS = [
    [('Billings by specialty in Q1 2026', f"SELECT specialty,SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on>='2026-01-01' AND billed_on<'2026-04-01' GROUP BY 1"),
     ('Only Harbour', f"SELECT specialty,SUM(bill_amount) {BILLS} WHERE {OK} AND site_name='Harbour' AND billed_on>='2026-01-01' AND billed_on<'2026-04-01' GROUP BY 1"),
     ('What about collections?', f"SELECT specialty,SUM(paid_amount) {PAID} WHERE site_name='Harbour' AND paid_on>='2026-01-01' AND paid_on<'2026-04-01' GROUP BY 1"),
     ('Actually use Oakfield instead', f"SELECT specialty,SUM(paid_amount) {PAID} WHERE site_name='Oakfield' AND paid_on>='2026-01-01' AND paid_on<'2026-04-01' GROUP BY 1"),
     ('And for April 2026?', f"SELECT specialty,SUM(paid_amount) {PAID} WHERE site_name='Oakfield' AND paid_on LIKE '2026-04%' GROUP BY 1"),
     ('Remove the site filter', f"SELECT specialty,SUM(paid_amount) {PAID} WHERE paid_on LIKE '2026-04%' GROUP BY 1"),
     ('Split it by insurer instead', f"SELECT insurer,SUM(paid_amount) {PAID} WHERE paid_on LIKE '2026-04%' GROUP BY 1")],
    [('How many visits last month?', "SELECT COUNT(*) FROM visits WHERE visit_date LIKE '2026-04%'"),
     ('How many of those were no-shows?', "SELECT COUNT(*) FROM visits WHERE visit_date LIKE '2026-04%' AND outcome='no-show'"),
     ('How does that compare to the month before?', "SELECT SUM(visit_date LIKE '2026-04%'),SUM(visit_date LIKE '2026-03%') FROM visits WHERE outcome='no-show' AND visit_date>='2026-03-01' AND visit_date<'2026-05-01'"),
     ('Average bill in 2025', f"SELECT AVG(bill_amount) FROM bills b WHERE {OK} AND billed_on LIKE '2025%'")],
    [('Billings by site in April 2026', f"SELECT site_name,SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on LIKE '2026-04%' GROUP BY 1"),
     ('What about the month before that?', f"SELECT site_name,SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on LIKE '2026-03%' GROUP BY 1"),
     ('And the year before?', f"SELECT site_name,SUM(bill_amount) {BILLS} WHERE {OK} AND billed_on LIKE '2025-03%' GROUP BY 1")],
]


@pytest.fixture(scope='module')
def data(tmp_path_factory):
    path = tmp_path_factory.mktemp('clinic') / 'clinic.db'
    build(path)
    return path


@pytest.fixture
def clinic(client, database, data, monkeypatch):
    path = database.parent / 'clinic.db'
    path.write_bytes(data.read_bytes())
    monkeypatch.setattr(get_settings(), 'today', TODAY)
    assert client.post('/api/databases/activate', json={'name': 'clinic.db'}).status_code == 200
    current = client.get('/api/context').json()
    saved = client.post('/api/context', json={k: current[k] for k in ('database', 'fingerprint', 'version')} | {'terms': []} | DEFINITIONS)
    assert saved.status_code == 200, saved.text

    def ask(question, conversation=None):
        return client.post('/api/query', json={'question': question, 'conversation': conversation}).json()

    def truth(sql):
        with closing(sqlite3.connect(path)) as db:
            return db.execute(sql).fetchall()
    ask.truth, ask.client, ask.path = truth, client, path
    return ask


def close(a, b):
    return a == b or isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) < .006


def right(body, expected):
    """Each expected row is found once, with every expected cell, and there are no other rows."""
    rows = [list(r.values()) for r in body.get('rows', [])]
    if len(rows) != len(expected):
        return False
    for want in expected:
        hit = next((r for r in rows if all(any(close(w, v) for v in r) for w in want)), None)
        if hit is None:
            return False
        rows.remove(hit)
    return True


@pytest.mark.parametrize('question,sql', [a for a in ANSWERS if a[1]])
def test_the_figure_is_the_one_worked_out_by_hand(clinic, question, sql):
    body = clinic(question)
    assert right(body, clinic.truth(sql)), (body.get('message'), body.get('sql'), body.get('rows', [])[:3], clinic.truth(sql)[:3])


@pytest.mark.parametrize('question', DECLINED)
def test_what_the_data_cannot_show_is_declined(clinic, question):
    body = clinic(question)
    assert body.get('status') == 'clarification_required', body.get('sql')


# Each was once answered with patients registered in that period, which is a different number.
@pytest.mark.parametrize('question,offer', [('How many patients did we see in April 2026?', 'Active patients in April 2026'), ('How many distinct patients came in last quarter?', 'Active patients last quarter')])
def test_doing_something_is_not_dated_by_registration(clinic, question, offer):
    body = clinic(question)
    assert body['status'] == 'clarification_required' and offer in body['suggestions']
    label = ("v.visit_date LIKE '2026-04%'" if 'April' in offer else "v.visit_date>='2026-01-01' AND v.visit_date<'2026-04-01'")
    assert right(clinic(offer), clinic.truth(f"SELECT COUNT(DISTINCT patient_id) FROM visits v WHERE outcome='attended' AND {label}"))


@pytest.mark.parametrize('turns', CONVERSATIONS)
def test_a_conversation_keeps_what_was_not_changed(clinic, turns):
    state = None
    for question, sql in turns:
        body = clinic(question, state)
        assert right(body, clinic.truth(sql)), (question, body.get('message'), body.get('sql'), body.get('rows', [])[:3], clinic.truth(sql)[:3])
        state = body['conversation']
