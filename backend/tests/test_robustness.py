"""Awkward data, slow queries, bad model replies and busy servers produce explanations, not crashes."""
import asyncio
from contextlib import closing
import random
import sqlite3

import pytest

from app.ai.ollama import ModelReplyError, OllamaClient
from app.core.config import get_settings
from app.core.security import RequestBoundary
from app.database.schema import SchemaCatalog
from app.database.sqlite import QueryTimeoutError, SQLiteAdapter
from app.metrics.funnel import FunnelRequest, funnel
from app.query_engine.validator import UnsafeQueryError, validate_sql


def run(database,script):
    with closing(sqlite3.connect(database)) as db:
        db.executescript(script)
        db.commit()


def test_periods_stop_at_the_selected_end(client,database):
    run(database,"INSERT INTO events VALUES(10,2,'x','2026-01-05',1),(11,2,'x','2026-01-31',1);INSERT INTO users VALUES(3,'2026-01-01','a','US','m');INSERT INTO events VALUES(12,3,'x','2026-01-08',1)")
    body=client.get('/api/metrics/activity?start=2026-01-05&end=2026-01-06').json()
    assert body['weekly']==[{'period':'2026-01-05','active_users':1}]  # user 3 was active on the 8th
    assert body['summary']['latest_mau']==2
    assert body['summary']['dau_mau_ratio']==.5


def test_retention_without_event_types(client,database):
    before=client.get('/api/metrics/retention').json()
    run(database,'ALTER TABLE events DROP COLUMN event_type')
    after=client.get('/api/metrics/retention')
    assert after.status_code==200
    assert after.json()['cohorts']==before['cohorts']
    assert after.json()['activation']['rate'] is None
    assert 'Not available' in after.json()['activation_definition']


def test_experiments_are_judged_one_by_one(client,database):
    run(database,"""CREATE TABLE experiments(experiment_id TEXT,experiment_name TEXT);
      CREATE TABLE experiment_assignments(experiment_id TEXT,user_id INTEGER,variant TEXT,assigned_at TEXT);
      INSERT INTO experiments VALUES('good','Good'),('abc','Three groups'),('o''brien','Quoted');
      INSERT INTO experiment_assignments VALUES('good',1,'control','2026-01-03'),('good',2,'treatment','2026-01-03'),
        ('abc',1,'A','2026-01-03'),('abc',2,'B','2026-01-03'),('o''brien',1,'control','not a date');
      INSERT INTO events VALUES(10,2,'purchase','2026-01-04',2),(11,1,'app_open','2026-01-20',1);""")
    response=client.get('/api/experiments')
    assert response.status_code==200
    good,abc,quoted=response.json()
    assert good['groups']=={'control':{'users':1,'conversions':0},'treatment':{'users':1,'conversions':1}}
    assert abc['status']=='not_analyzable' and 'A or B' in abc['reason']
    assert quoted['status']=='not_analyzable' and 'timestamp' in quoted['reason']


def test_funnel_matches_a_plain_walk_through_events(client,database):
    random.seed(4)
    steps=['a','b','a','c']
    events=[(100+i,random.randint(1,2),random.choice('abcd'),f'2026-02-{random.randint(1,28):02} {random.randint(0,3):02}:00:00',1) for i in range(60)]
    with closing(sqlite3.connect(database)) as db:
        db.execute('DELETE FROM events')
        db.executemany('INSERT INTO events VALUES(?,?,?,?,?)',events)
        db.commit()
        stamps={e[0]:t for e,t in zip(events,[db.execute('SELECT julianday(?)',(e[3],)).fetchone()[0] for e in events])}
    for window in (1,3,9):
        expected=[0]*4
        for user in (1,2):
            mine=sorted((stamps[e[0]],e[2]) for e in events if e[1]==user)
            start=next(t for t,kind in mine if kind=='a')
            if start+window>max(stamps.values()):
                continue
            at,reached=start,1
            for t,kind in mine:
                if reached<4 and kind==steps[reached] and at<t<=start+window:
                    at,reached=t,reached+1
            for i in range(reached):
                expected[i]+=1
        result=funnel(SQLiteAdapter(database),FunnelRequest(steps=steps,window_days=window))
        assert [s['users'] for s in result['steps']]==expected
    assert client.post('/api/metrics/funnel',json={'steps':["it's",'b']}).json()['steps'][0]['users']==0


def test_binary_and_undecodable_values_are_shown_safely(client,database):
    run(database,"""CREATE TABLE files(file_id INTEGER PRIMARY KEY,status TEXT,content BLOB);
      INSERT INTO files VALUES(1,X'FFFE',X'FF0001'),(2,CAST(X'41FF42' AS TEXT),NULL),(3,'ok',NULL);""")
    assert client.get('/api/schema').status_code==200
    rows=client.post('/api/query',json={'question':'Show all files'}).json()['rows']
    assert rows[0]['content']=='<binary, 3 bytes>' and rows[1]['status']=='A\ufffdB'


def test_slow_and_broken_reads_are_explained(client,monkeypatch):
    def fail(error):
        def execute(*args,**kwargs):
            raise error
        monkeypatch.setattr(SQLiteAdapter,'execute_readonly',execute)
        return client.get('/api/metrics/retention')
    slow=fail(QueryTimeoutError('x'))
    assert slow.status_code==408 and 'shorter period' in slow.json()['detail']
    assert fail(sqlite3.DatabaseError('malformed')).status_code==422


@pytest.mark.parametrize('reply',['not json','[]','{"sql": 5}','{}','{"sql": " "}'])
def test_a_malformed_model_reply_asks_instead_of_crashing(client,monkeypatch,reply):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'response':reply}
    async def post(*args,**kwargs): return Response()
    async def available(self): return True
    monkeypatch.setattr('app.ai.ollama.httpx.AsyncClient.post',post)
    with pytest.raises(ModelReplyError):
        asyncio.run(OllamaClient('http://x','m',None)._request_sql('q'))
    # A planned question still gets its verified answer when the preferred model fails.
    monkeypatch.setattr(OllamaClient,'available',available)
    monkeypatch.setenv('VEYRA_PREFER_MODEL_SQL','true')
    get_settings.cache_clear()
    body=client.post('/api/query',json={'question':'Count users by country'}).json()
    assert body['metadata']['source']!='ollama' and len(body['rows'])==2


@pytest.mark.parametrize('sql',[
    'WITH sqlite_master AS (SELECT * FROM sqlite_master) SELECT * FROM sqlite_master',
    'WITH "SQLITE_SCHEMA" AS (SELECT 1) SELECT * FROM "SQLITE_SCHEMA"',
    'SELECT * FROM main.sqlite_master',
    "SELECT * FROM pragma_table_info('users')",
])
def test_internal_tables_stay_out_of_reach(database,sql):
    with pytest.raises(UnsafeQueryError):
        validate_sql(sql,SchemaCatalog(SQLiteAdapter(database).discover_schema()))


def test_requests_queue_when_the_server_is_full(monkeypatch):
    monkeypatch.setenv('VEYRA_MAX_CONCURRENT_REQUESTS','2')
    get_settings.cache_clear()
    async def scenario():
        async def application(scope,receive,send):
            await asyncio.sleep(.02)
            await send({'type':'http.response.start','status':200,'headers':[]})
        boundary,statuses=RequestBoundary(application),[]
        async def send(message): statuses.append(message['status'])
        await asyncio.gather(*[boundary({'type':'http','path':'/api/schema','headers':[],'method':'GET'},None,send) for _ in range(10)])
        assert statuses==[200]*10 and boundary.waiting==0
    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_uploads_can_be_deleted_but_nothing_else(client,database):
    content=database.read_bytes()
    name=client.post('/api/databases/upload?filename=old.db',content=content,headers={'content-type':'application/octet-stream'}).json()['name']
    client.post('/api/databases/activate',json={'name':name})
    current=client.get('/api/context').json()
    client.post('/api/context',json={k:current[k] for k in ('database','fingerprint','version','terms')}|{'notes':[{'table':'users','text':'x'}]})
    delete=lambda target: client.post('/api/databases/delete',json={'name':target})
    assert delete(name).status_code==422  # connected
    client.post('/api/databases/activate',json={'name':database.name})
    assert delete(database.name).status_code==422
    (database.parent/'mine.db').write_bytes(content)
    assert delete('mine.db').status_code==422 and delete('uploads/../mine.db').status_code==422
    assert delete(name).status_code==200
    assert not (database.parent/name).exists() and not list((database.parent/'.veyra-context').glob('*'))
    assert client.post('/api/databases/delete',json={'name':name},headers={'origin':'https://evil.example'}).status_code==403


def test_upload_storage_is_limited(client,database,monkeypatch):
    monkeypatch.setattr('app.database.registry.MAX_UPLOADS_BYTES',len(database.read_bytes())+10)
    send=lambda: client.post('/api/databases/upload?filename=a.db',content=database.read_bytes(),headers={'content-type':'application/octet-stream'})
    assert send().status_code==201
    assert send().status_code==422 and 'storage limit' in send().json()['detail']


def test_growth_defaults_to_the_periods_that_hold_data(client,database):
    run(database,"CREATE TABLE orders(order_id INTEGER,user_id INTEGER,order_timestamp TEXT,revenue REAL);INSERT INTO orders VALUES(1,1,'2025-11-05',5),(2,1,'2026-01-20',9)")
    body=client.get('/api/metrics/growth').json()
    assert (body['start'],body['end'],body['summary']['revenue'])==('2025-10-01','2026-01-20',14)
    assert 'on or before' in client.get('/api/metrics/growth?start=2026-02-01&end=2026-01-01').json()['detail']
