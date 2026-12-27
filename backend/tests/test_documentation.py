"""Descriptions travel with a dataset; unclear columns are listed; prose never becomes an answer."""
from contextlib import closing
import json
import sqlite3

import pytest

from app.database.schema import SchemaCatalog
from app.database.sqlite import SQLiteAdapter


@pytest.fixture
def legacy(client,database):
    path=database.parent/'legacy.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
        CREATE TABLE clients(client_id INTEGER PRIMARY KEY,country TEXT,seg3 TEXT);
        CREATE TABLE sales( -- One row per completed checkout
          sale_id INTEGER PRIMARY KEY,
          client_id INTEGER, -- buyer
          note TEXT DEFAULT '--none', -- free text from support
          gmv_usd REAL,   -- Turnover in US dollars, before refunds
          status TEXT,
          sold_at TEXT
        );
        INSERT INTO clients VALUES(1,'US','a');
        INSERT INTO sales VALUES(1,1,'x',10,'ok','2026-01-01'),(2,1,'y',15,'ok','2026-01-02');
        ''')
        db.commit()
    client.post('/api/databases/activate',json={'name':'legacy.db'})

    def save(**changes):
        current=client.get('/api/context').json()
        return client.post('/api/context',json={k:current[k] for k in ('database','fingerprint','version','terms','notes')}|changes)
    client.save,client.path=save,path
    return client


def ask(client,question):
    return client.post('/api/query',json={'question':question}).json()


def test_comments_in_the_database_are_read_as_documentation(legacy):
    notes={(n['table'],n['column']):n['text'] for n in legacy.get('/api/context').json()['database_notes']}
    assert notes=={('sales',None):'One row per completed checkout',('sales','client_id'):'buyer',
        ('sales','note'):'free text from support',('sales','gmv_usd'):'Turnover in US dollars, before refunds'}


def test_unclear_columns_are_listed_until_documented(legacy):
    review={(r['table'],r['column']):r['reason'] for r in legacy.get('/api/context').json()['review']}
    assert set(review)=={('clients','seg3'),('sales','status')}  # gmv_usd and client_id already have comments
    saved=legacy.save(notes=[{'table':'clients','column':'seg3','text':'Marketing segment, a to c'}])
    assert saved.status_code==200
    assert [r['column'] for r in saved.json()['review']]==['status']


def test_clear_schemas_are_not_nagged(client):
    assert client.get('/api/context').json()['review']==[
        {'table':'events','column':'session_id','reason':'Looks like a link to sessions, but the database does not declare it, so questions cannot combine the two tables.'}]


def test_a_description_suggests_but_never_answers(legacy):
    body=ask(legacy,'Total turnover in January 2026')
    assert body['status']=='clarification_required'
    assert '"turnover" appears in the description of sales.gmv_usd' in body['message']
    assert body['suggestions'][0]=='Total gmv usd in January 2026'
    assert list(ask(legacy,body['suggestions'][0])['rows'][0].values())==[25]


def test_a_persons_note_replaces_the_database_comment(legacy):
    assert legacy.save(notes=[{'table':'sales','column':'gmv_usd','text':'Gross merchandise value'}]).status_code==200
    assert 'appears in the description' not in ask(legacy,'Total turnover')['message']
    assert ask(legacy,'Total merchandise')['suggestions'][0]=='Total gmv usd'


@pytest.mark.parametrize('notes,reason',[
    ([{'table':'nope','column':None,'text':'x'}],'no table'),
    ([{'table':'sales','column':'nope','text':'x'}],'no column'),
    ([{'table':'sales','column':None,'text':'x'},{'table':'sales','column':None,'text':'y'}],'twice'),
])
def test_unusable_descriptions_are_rejected(legacy,notes,reason):
    response=legacy.save(notes=notes)
    assert response.status_code==422 and reason in response.json()['detail']
    assert legacy.get('/api/context').json()['version']==0


def test_descriptions_persist_and_pause_with_the_schema(legacy):
    legacy.save(notes=[{'table':'clients','column':None,'text':'People who bought something, also shoppers'}])
    stored=json.loads(next((legacy.path.parent/'.veyra-context').glob('*.json')).read_text())
    assert 'review' not in stored and 'database_notes' not in stored
    assert ask(legacy,'How many shoppers are there?')['suggestions'][0]=='How many clients are there?'
    with closing(sqlite3.connect(legacy.path)) as db:
        db.execute('ALTER TABLE clients ADD COLUMN extra TEXT')
    assert legacy.get('/api/context').json()['stale'] is True
    assert 'appears in the description' not in ask(legacy,'How many shoppers are there?')['message']


def test_model_context_includes_descriptions_on_one_line(legacy):
    catalog=SchemaCatalog(SQLiteAdapter(legacy.path).discover_schema())
    catalog.descriptions={('sales','gmv_usd'):'Turnover\nin dollars'}
    assert 'NOTE sales.gmv_usd: Turnover in dollars' in catalog.prompt_context(['sales'])
    assert 'NOTE' not in catalog.prompt_context(['clients'])


def test_digits_in_column_names_are_not_conditions(legacy):
    with closing(sqlite3.connect(legacy.path)) as db:
        db.executescript('ALTER TABLE sales ADD COLUMN gm_v1 REAL;UPDATE sales SET gm_v1=sale_id*2')
    assert legacy.save(terms=[{'phrase':'gross margin','table':'sales','column':'gm_v1','value':None}]).status_code==200
    assert list(ask(legacy,'Total gross margin by status')['rows'][0].values())==['ok',6]
    assert list(ask(legacy,'Total gm_v1')['rows'][0].values())==[6]
    # A digit outside the name is still an unexplained condition.
    assert ask(legacy,'Total gross margin by status for 7')['status']=='clarification_required'
