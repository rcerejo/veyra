"""Which date a question means: the one it names, then the workspace default, then ask."""
from contextlib import closing
import sqlite3

import pytest


@pytest.fixture
def shop(client,database):
    path=database.parent/'dates.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
        CREATE TABLE customers(customer_id INTEGER PRIMARY KEY,country TEXT);
        CREATE TABLE orders(order_id INTEGER PRIMARY KEY,customer_id INTEGER REFERENCES customers,status TEXT,amount REAL,
          created_at TEXT,shipped_at TEXT,paid_at TEXT,legacy_date TEXT);
        CREATE TABLE visits(visit_id INTEGER PRIMARY KEY,visit_start TEXT,visit_end TEXT,memo TEXT);
        INSERT INTO customers VALUES(1,'US'),(2,'CA');
        INSERT INTO orders VALUES
          (1,1,'paid',10,'2026-02-27','2026-03-02','2026-03-01','02/27/2026'),
          (2,1,'open',20,'2026-03-05','2026-04-01',NULL,'03/05/2026'),
          (3,2,'paid',40,'2026-03-06','2026-03-09','2026-04-02','03/06/2026');
        INSERT INTO visits VALUES(1,'2026-03-01T10:00:00','2026-03-01T11:00:00','2026 plan');
        ''')
        db.commit()
    client.post('/api/databases/activate',json={'name':'dates.db'})

    def choose(**tables):
        current=client.get('/api/context').json()
        return client.post('/api/context',json={k:current[k] for k in ('database','fingerprint','version','terms','notes')}
            |{'dates':[{'table':t,'column':c} for t,c in tables.items()]})

    def ask(question):
        return client.post('/api/query',json={'question':question}).json()
    ask.choose,ask.client,ask.path=choose,client,path
    return ask


def rows(body):
    assert 'rows' in body,body
    return [list(r.values()) for r in body['rows']]


def test_without_a_default_the_choices_are_offered_and_run(shop):
    body=shop('Count orders in March 2026')
    assert 'several dates: created_at, shipped_at, paid_at, legacy_date' in body['message']
    assert body['suggestions'][:2]==['Count orders created in March 2026','Count orders shipped in March 2026']
    assert rows(shop(body['suggestions'][1]))==[[2]]


@pytest.mark.parametrize('question,expected',[
    ('Count orders in March 2026',[[2]]),
    ('Total amount by month',[['2026-02',10],['2026-03',60]]),
    ('Which month had the most orders?',[['2026-03',2]]),
    ('Top 1 customers by amount in March 2026',[[2,40]]),
    # A date named in the question beats the default.
    ('Count orders shipped in March 2026',[[2]]),
    ('Total amount shipped by month',[['2026-03',50],['2026-04',20]]),
    ('Count orders shipped to US customers in March 2026',[[1]]),
    ('Count orders paid in April 2026',[[1]]),
    # "Paid" here is the status, so the default date still applies.
    ('Count paid orders in March 2026',[[1]]),
])
def test_named_date_then_default(shop,question,expected):
    assert shop.choose(orders='created_at').status_code==200
    assert rows(shop(question))==expected


def test_an_applied_default_is_reported_only_when_used(shop):
    shop.choose(orders='created_at')
    reading={'phrase':'dates for orders','meaning':'orders.created_at','source':'workspace'}
    assert shop('Count orders in March 2026')['interpretations']==[reading]
    assert shop('Count orders shipped in March 2026')['interpretations']==[]
    assert shop('Count orders')['interpretations']==[]


def test_two_named_dates_are_not_merged(shop):
    shop.choose(orders='created_at')
    assert shop('Count shipped orders created in March 2026')['status']=='clarification_required'


def test_dates_hidden_by_their_name_can_be_chosen(shop):
    choices={c['table']:c['columns'] for c in shop.client.get('/api/context').json()['date_choices']}
    assert choices=={'orders':['created_at','shipped_at','paid_at','legacy_date'],'visits':['visit_start','visit_end']}
    assert shop('Count visits by month')['status']=='clarification_required'
    assert shop.choose(visits='visit_start').status_code==200
    assert rows(shop('Count visits by month'))==[['2026-03',1]]


def test_unusable_defaults_are_rejected(shop):
    bad=shop.choose(orders='legacy_date')
    assert bad.status_code==422 and 'cannot be the default date' in bad.json()['detail']
    assert shop.choose(orders='nope').status_code==422
    assert shop.client.get('/api/context').json()['version']==0


def test_default_pauses_when_the_schema_changes(shop):
    shop.choose(orders='created_at')
    with closing(sqlite3.connect(shop.path)) as db:
        db.execute('ALTER TABLE orders ADD COLUMN extra TEXT')
    assert shop('Count orders in March 2026')['status']=='clarification_required'


def test_built_in_templates_respect_the_default(client,database):
    with closing(sqlite3.connect(database)) as db:
        db.executescript('''CREATE TABLE orders(order_id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(user_id),order_timestamp TEXT,paid_at TEXT,revenue REAL);
          INSERT INTO orders VALUES(1,1,'2026-03-30','2026-04-01',7);''')
    question={'question':'What was the total revenue in March 2026?'}
    assert list(client.post('/api/query',json=question).json()['rows'][0].values())==[7]
    current=client.get('/api/context').json()
    body={k:current[k] for k in ('database','fingerprint','version','terms','notes')}|{'dates':[{'table':'orders','column':'paid_at'}]}
    assert client.post('/api/context',json=body).status_code==200
    assert list(client.post('/api/query',json=question).json()['rows'][0].values())==[None]
