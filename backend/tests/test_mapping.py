"""Dashboards read a workspace's own tables, with the same formulas and unchanged files."""
from contextlib import closing
import hashlib
import sqlite3

import pytest

USERS={'user_id':'CustID','signup_date':'joined','country':'nation'}
EVENTS={'user_id':'cust','event_timestamp':'at_unix','event_type':'action'}


@pytest.fixture
def shop(client,database):
    """The standard test data under other names, with event times stored as Unix seconds."""
    path=database.parent/'shop.db'
    with closing(sqlite3.connect(database)) as db:
        users=db.execute('SELECT user_id,signup_date,country FROM users').fetchall()
        events=db.execute("SELECT user_id,event_type,unixepoch(event_timestamp) FROM events").fetchall()
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''CREATE TABLE "my customers"(CustID INTEGER PRIMARY KEY,joined TEXT,nation TEXT,user_id TEXT);
          CREATE TABLE activity_log(cust INTEGER REFERENCES "my customers",action TEXT,at_unix INTEGER);
          CREATE TABLE sales(sale_id INTEGER PRIMARY KEY,cust INTEGER,sold_on TEXT,amount REAL,price_label TEXT);
          INSERT INTO sales VALUES(1,1,'2026-01-03',10,'$10'),(2,1,'2026-01-04',5,'$5');''')
        db.executemany('INSERT INTO "my customers" VALUES(?,?,?,\'legacy\')',users)
        db.executemany('INSERT INTO activity_log VALUES(?,?,?)',events)
        db.commit()
    standard={url:client.get(url).json() for url in URLS}
    client.post('/api/databases/activate',json={'name':'shop.db'})

    def save(*mappings):
        current=client.get('/api/context').json()
        return client.post('/api/context',json={k:current[k] for k in ('database','fingerprint','version','terms','notes','dates')}
            |{'mappings':[{'role':r,'table':t,'columns':c} for r,t,c in mappings]})
    client.save,client.path,client.standard=save,path,standard
    return client


URLS=('/api/metrics/retention','/api/metrics/activity','/api/metrics/events')
BOTH=(('users','my customers',USERS),('events','activity_log',EVENTS))


def test_mapped_data_gives_the_same_results_and_leaves_the_file_alone(shop):
    refused=shop.get('/api/metrics/retention')
    assert refused.status_code==422 and 'Users (User ID, Signup date)' in refused.json()['detail']
    before=hashlib.sha256(shop.path.read_bytes()).hexdigest()
    saved=shop.save(*BOTH)
    assert saved.status_code==200
    assert saved.json()['mappings'][1]['formats']=={'event_timestamp':'unix'}
    assert {r['role']:r['status'] for r in saved.json()['roles']}['users']=='mapped'
    for url in URLS:
        body=shop.get(url).json()
        if 'summary' in body:  # The renamed copy has no sessions.
            for data in (body,shop.standard[url]):
                data['summary']|={'sessions_per_user':None,'average_session_duration_seconds':None}
        assert body==shop.standard[url]
    assert hashlib.sha256(shop.path.read_bytes()).hexdigest()==before


def test_ask_veyra_still_uses_the_real_names(shop):
    shop.save(*BOTH)
    body=shop.post('/api/query',json={'question':'Count activity_log by action'}).json()
    assert 'activity_log' in body['sql'] and 'main.' not in body['sql']
    assert {t['name'] for t in shop.get('/api/schema').json()['tables']}=={'my customers','activity_log','sales'}


def test_guesses_are_offered_but_not_applied(shop):
    roles={r['role']:r for r in shop.get('/api/context').json()['roles']}
    assert roles['events']['suggestion']=={'table':'activity_log','columns':{'user_id':'cust','event_type':'action'}}
    assert roles['orders']['suggestion']['columns']=={'user_id':'cust','order_timestamp':'sold_on','revenue':'amount'}
    assert roles['experiments']['suggestion'] is None
    assert shop.get('/api/metrics/activity').status_code==422


def test_overview_works_without_events_or_channels(shop):
    assert shop.save(BOTH[0],('orders','sales',{'user_id':'cust','order_timestamp':'sold_on','revenue':'amount'})).status_code==200
    body=shop.get('/api/metrics/growth').json()
    assert body['summary']['revenue']==15 and body['summary']['returning_users'] is None
    assert body['channels']==[]


@pytest.mark.parametrize('mapping,reason',[
    (('users','nope',USERS),'no table'),
    (('users','my customers',{'user_id':'nope'}),'no column'),
    (('users','my customers',{'signup_date':'joined'}),'choose a column for User ID'),
    (('users','my customers',{'user_id':'CustID','colour':'nation'}),'no field'),
    (('users','my customers',{'user_id':'nation','signup_date':'nation'}),'does not hold dates'),
    (('users','sales',{'user_id':'cust'}),'one row per person'),
    (('orders','sales',{'user_id':'cust','order_timestamp':'sold_on','revenue':'price_label'}),'not stored as a number'),
    (('secrets','sales',{}),'not something the dashboards use'),
])
def test_mappings_that_would_mislead_are_refused(shop,mapping,reason):
    response=shop.save(mapping)
    assert response.status_code==422 and reason in response.json()['detail']
    assert shop.get('/api/context').json()['mappings']==[]


def test_tables_with_different_user_ids_are_refused(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.execute('UPDATE activity_log SET cust=cust+1000')
        db.commit()
    assert 'None of the first 3 user IDs' in shop.save(*BOTH).json()['detail']


def test_mapping_pauses_and_can_be_reviewed_after_a_schema_change(shop):
    shop.save(*BOTH)
    with closing(sqlite3.connect(shop.path)) as db:
        db.execute('ALTER TABLE "my customers" DROP COLUMN nation')
    context=shop.get('/api/context').json()
    assert context['stale'] and [m['role'] for m in context['mappings']]==['events']
    assert shop.get('/api/metrics/activity').status_code==422
    response=shop.save(('users','my customers',{'user_id':'CustID','signup_date':'joined'}),BOTH[1])
    assert response.status_code==200 and not response.json()['stale']


def test_missing_events_are_named(client,database):
    detail=client.get('/api/metrics/retention').json()['activation_definition']
    assert 'no event named purchase' in detail
    with closing(sqlite3.connect(database)) as db:
        db.executescript('CREATE TABLE experiments(experiment_id,experiment_name);CREATE TABLE experiment_assignments(experiment_id,user_id,variant,assigned_at)')
    assert 'Choose one of: app_open' in client.get('/api/experiments').json()['detail']


SALES={'user_id':'cust','order_timestamp':'sold_on','revenue':'amount'}


def with_filters(client,mappings):
    current=client.get('/api/context').json()
    return client.post('/api/context',json={k:current[k] for k in ('database','fingerprint','version','terms','notes','dates')}
        |{'mappings':[{'role':r,'table':t,'columns':c,'filters':[{'column':a,'keep':k,'values':v} for a,k,v in f]} for r,t,c,f in mappings]})


@pytest.fixture
def refunds(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.executescript("""ALTER TABLE sales ADD COLUMN state TEXT;ALTER TABLE sales ADD COLUMN test INTEGER;
          INSERT INTO sales(cust,sold_on,amount) VALUES(2,'2026-01-04',100),(2,'2026-01-04',1000);
          UPDATE sales SET state=CASE amount WHEN 10 THEN 'paid' WHEN 5 THEN 'it''s refunded' WHEN 100 THEN 'Paid' END, test=amount=5;""")
        db.commit()
    return shop


@pytest.mark.parametrize('filters,revenue',[
    ([],1115),
    ([('state','only',['paid'])],10),
    ([('state','only',['paid','Paid'])],110),
    ([('state','only',['paid',None])],1010),
    # Empty cells are kept unless they are left out by name.
    ([('state','except',["it's refunded"])],1110),
    ([('state','except',["it's refunded",None])],110),
    ([('test','except',['1'])],1110),
    ([('state','only',['paid','Paid']),('test','only',['0'])],110),
])
def test_filters_decide_which_orders_count(refunds,filters,revenue):
    saved=with_filters(refunds,[('users','my customers',USERS,[]),('orders','sales',SALES,filters)])
    assert saved.status_code==200,saved.json()
    assert refunds.get('/api/metrics/growth').json()['summary']['revenue']==revenue
    assert len(refunds.get('/api/metrics/filters').json()['filters'])==len(filters)


def test_leaving_out_a_person_leaves_out_what_they_did(shop):
    everything=[('users','my customers',USERS,[]),('events','activity_log',EVENTS,[]),('orders','sales',SALES,[])]
    assert with_filters(shop,everything).status_code==200
    assert shop.get('/api/metrics/activity').json()['summary']['latest_mau']==2
    everything[0]=('users','my customers',USERS,[('nation','except',['US'])])  # user 1
    assert with_filters(shop,everything).status_code==200
    assert shop.get('/api/metrics/activity').json()['summary']['latest_mau']==1
    assert shop.get('/api/metrics/growth').json()['summary']['revenue']==0


def test_people_filters_reach_tables_found_automatically(client,database):
    with closing(sqlite3.connect(database)) as db:
        db.execute("INSERT INTO events VALUES(9,77,'x','2026-01-04',1)")  # not in users: kept
        db.commit()
    role=next(r for r in client.get('/api/context').json()['roles'] if r['role']=='users')
    assert role['status']=='found' and role['suggestion']['columns']['user_id']=='user_id'
    assert with_filters(client,[('users','users',role['suggestion']['columns'],[('country','only',['CA'])])]).status_code==200
    body=client.get('/api/metrics/activity').json()
    assert body['summary']['latest_mau']==2 and body['summary']['sessions_per_user']==1


def test_a_filter_can_pick_one_row_per_person(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.executescript("CREATE TABLE history(id INTEGER,since TEXT,current INTEGER);INSERT INTO history VALUES(1,'2026-01-01',0),(1,'2026-01-01',1),(2,'2026-01-02',1)")
        db.commit()
    columns={'user_id':'id','signup_date':'since'}
    assert 'one row per person' in with_filters(shop,[('users','history',columns,[])]).json()['detail']
    assert with_filters(shop,[('users','history',columns,[('current','only',['1'])]),('events','activity_log',EVENTS,[])]).status_code==200
    assert shop.get('/api/metrics/activity').json()['summary']['latest_mau']==2  # user 1 is still a current person


def test_unusable_filters_are_refused(refunds):
    save=lambda filters: with_filters(refunds,[('orders','sales',SALES,filters)])
    assert 'leave no rows' in save([('state','only',['typo'])]).json()['detail']
    assert 'no column' in save([('nope','only',['x'])]).json()['detail']
    assert 'one filter only' in save([('state','only',['paid']),('state','except',['x'])]).json()['detail']
    assert save([('state','only',[])]).status_code==422


def test_new_data_does_not_block_unrelated_edits(refunds):
    assert with_filters(refunds,[('orders','sales',SALES,[('state','only',['paid'])])]).status_code==200
    with closing(sqlite3.connect(refunds.path)) as db:
        db.execute("DELETE FROM sales WHERE state='paid'")
        db.commit()
    current=refunds.get('/api/context').json()
    body={k:current[k] for k in ('database','fingerprint','version','terms','dates','mappings')}|{'notes':[{'table':'sales','text':'Orders'}]}
    assert refunds.post('/api/context',json=body).status_code==200


def test_values_to_choose_from(refunds):
    get=lambda column,table='sales': refunds.get('/api/values',params={'table':table,'column':column})
    assert get('state').json()=={'values':[{'value':None,'rows':1},{'value':'Paid','rows':1},{'value':"it's refunded",'rows':1},{'value':'paid','rows':1}],'too_many':False}
    assert get('nope').status_code==422 and get('name','sqlite_master').status_code==422
    with closing(sqlite3.connect(refunds.path)) as db:
        db.executemany('INSERT INTO sales(state) VALUES(?)',[(str(i),) for i in range(60)])
        db.commit()
    assert get('state').json()=={'values':[],'too_many':True}


def test_questions_use_the_same_rows_as_the_dashboards(refunds):
    ask=lambda q,**o: refunds.post('/api/query',json={'question':q,**o}).json()
    assert with_filters(refunds,[('users','my customers',USERS,[('nation','except',['CA'])]),('orders','sales',SALES,[('state','except',["it's refunded"])])]).status_code==200
    # User 1 (US) keeps 10; the refund and everything by user 2 (CA) are left out, as on Overview.
    body=ask('Total amount')
    assert [list(r.values()) for r in body['rows']]==[[10]]==[[refunds.get('/api/metrics/growth').json()['summary']['revenue']]]
    assert len(body['filters_applied'])==2
    with closing(sqlite3.connect(refunds.path)) as db:
        assert db.execute(body['sql']).fetchall()==[(10,)]  # The SQL shown is the SQL that ran.
    assert ask('Total amount',apply_filters=False)['rows'][0]['sum_amount']==1115
    # A question about the filtered column is answered in full, and says so.
    body=ask('Sales by state')
    assert {r['dimension'] for r in body['rows']}>={"it's refunded"}
    assert 'sales.state was not applied' in body['explanation']


def test_a_mistyped_future_date_does_not_become_today(client,database):
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""CREATE TABLE orders(order_id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users,order_timestamp TEXT,revenue REAL);
          INSERT INTO orders VALUES(1,1,'2026-01-04',7)""")
        db.commit()
    before={url:client.get(url).json() for url in (*URLS,'/api/metrics/growth')}
    assert client.get('/api/metrics/filters').json()=={'filters':[],'warnings':[]}
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""INSERT INTO events VALUES(9,1,'app_open','2099-01-01T00:00:00',1);INSERT INTO sessions VALUES(9,1,'2099-01-01T00:00:00','2099-01-01T01:00:00');
          INSERT INTO orders VALUES(2,1,'2099-01-01',900)""")
        db.commit()
    assert {url:client.get(url).json() for url in before}==before
    warnings=client.get('/api/metrics/filters').json()['warnings']
    assert warnings[0]=='1 future date in events.event_timestamp ignored.' and len(warnings)==3
    with closing(sqlite3.connect(database)) as db:
        db.execute("UPDATE users SET signup_date='2099-01-01' WHERE user_id=2")
        db.commit()
    cohorts=client.get('/api/metrics/retention').json()['cohorts']
    assert [c['cohort'] for c in cohorts]==['2026-01-01']


def test_data_that_is_all_in_the_future_is_kept(client,database):
    with closing(sqlite3.connect(database)) as db:
        db.execute("UPDATE events SET event_timestamp=REPLACE(event_timestamp,'2026','2096')")
        db.commit()
    assert client.get('/api/metrics/activity').json()['summary']['latest_mau']==2
