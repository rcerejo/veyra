"""Vocabulary, identifier styles and related-table values on an unfamiliar schema."""
from contextlib import closing
import sqlite3

import pytest

from app.database.schema import SchemaCatalog
from app.query_engine.naming import is_date_name,is_identifier,tokens


@pytest.fixture
def shop(client,database):
    path=database.parent/'shop.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
        CREATE TABLE Region(RegionId INTEGER PRIMARY KEY,RegionName TEXT,CurrencyCode TEXT);
        CREATE TABLE Customer(CustomerId INTEGER PRIMARY KEY,Country TEXT,LoyaltyTier TEXT,RegionId INTEGER REFERENCES Region);
        CREATE TABLE SalesOrder(OrderId INTEGER PRIMARY KEY,CustomerId INTEGER REFERENCES Customer,OrderDate TEXT,
          SourceChannel TEXT,OrderStatus TEXT,NetAmt REAL);
        CREATE TABLE OrderLine(LineId INTEGER PRIMARY KEY,OrderId INTEGER REFERENCES SalesOrder,Qty INTEGER);
        INSERT INTO Region VALUES(1,'North','USD'),(2,'South','EUR');
        INSERT INTO Customer VALUES(1,'US','gold',1),(2,'IN','basic',2),(3,'US','basic',1);
        INSERT INTO SalesOrder VALUES(1,1,'2026-03-01','paid_search','shipped',100),(2,2,'2026-03-02','paid','shipped',50),
          (3,3,'2026-04-01','paid_search','cancelled',10),(4,1,'2026-04-02','paid','shipped',5);
        INSERT INTO OrderLine VALUES(1,1,4),(2,2,6),(3,4,1);
        ''')
        db.commit()
    assert client.post('/api/databases/activate',json={'name':'shop.db'}).status_code==200

    def ask(question):
        response=client.post('/api/query',json={'question':question})
        assert response.status_code==200,response.text
        return response.json()

    def teach(*terms,**changes):
        current=client.get('/api/context').json()
        body={k:current[k] for k in ('database','fingerprint','version')}|{'terms':list(terms)}|changes
        return client.post('/api/context',json=body)
    ask.teach,ask.path,ask.client=teach,path,client
    return ask


def values(body):
    assert 'rows' in body,body
    return [list(r.values()) for r in body['rows']]


def test_identifier_styles_read_as_words():
    assert tokens('CustomerID')==tokens('customer_id')==tokens('cust_id')=={'customer','id'}
    assert tokens('SKUCode')=={'sku','code'}
    assert is_identifier('SupportRepId') and is_identifier('ID') and not is_identifier('paid')
    assert is_date_name('createdAt') and is_date_name('shipped_on') and not is_date_name('format')


@pytest.mark.parametrize('question,expected',[
    ('How many sales orders are there?',[[4]]),
    ('Count sales orders by order status',[['shipped',3],['cancelled',1]]),
    ('Total net amount',[[165]]),
    ('Average quantity',[[11/3]]),
    ('Total net amount in March 2026',[[150]]),
    ('How much net amount came from US customers?',[[115]]),
    # Values stored on a parent, and two relationships away.
    ('Count sales orders from US customers',[[3]]),
    ('Count sales orders from gold customers',[[2]]),
    ('Total quantity for gold customers',[[5]]),
    ('Total net amount by order status for US customers',[['shipped',105],['cancelled',10]]),
    # The longer value wins: "paid search" is not also "paid".
    ('Count sales orders from paid search',[[2]]),
    ('Count paid sales orders',[[2]]),
    # Country "IN" is not the preposition, and "show us" is not the country.
    ('Count sales orders in March 2026',[[2]]),
    ('Count sales orders from IN customers',[[1]]),
    ('Count sales orders not from US customers',[[1]]),
    ('Count sales orders from US or IN customers',[[4]]),
    ('Show us customers',[[1,'US','gold',1],[2,'IN','basic',2],[3,'US','basic',1]]),
])
def test_questions_are_grounded(shop,question,expected):
    assert values(shop(question))==expected


@pytest.mark.parametrize('question',[
    'Count sales orders from platinum customers',
    'Count sales orders by order status for vip customers',
])
def test_unsupported_or_unknown_conditions_still_ask(shop,question):
    assert shop(question).get('status')=='clarification_required'


def test_customers_with_matching_orders_are_counted_once(shop):
    # Customer 1 has two shipped orders and customer 3 has none.
    assert sorted(values(shop('Count customers with shipped sales orders by country')))==[['IN',1],['US',1]]


def test_value_in_two_related_places_is_not_guessed(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.executescript("CREATE TABLE Tag(TagId INTEGER PRIMARY KEY,TagLabel TEXT);INSERT INTO Tag VALUES(1,'gold');"
            "CREATE TABLE Gift(GiftId INTEGER PRIMARY KEY,CustomerId INTEGER REFERENCES Customer,TagId INTEGER REFERENCES Tag);INSERT INTO Gift VALUES(1,1,1);")
    body=shop('Count gold gifts')
    assert 'could refer to' in body['message']
    assert values(shop('Count gifts for gold customers'))==[[1]]


def test_equal_relationship_paths_are_not_chosen_arbitrarily(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.executescript('''CREATE TABLE Bill(BillId INTEGER PRIMARY KEY,RegionId INTEGER REFERENCES Region);
            CREATE TABLE Audit(AuditId INTEGER PRIMARY KEY,CustomerId INTEGER REFERENCES Customer,BillId INTEGER REFERENCES Bill);''')
    assert 'more than one table' in shop('Count audits by currency code')['message']


def test_everyday_synonym_is_applied_and_reported(shop):
    body=shop('How many clients are there?')
    assert values(body)==[[3]]
    assert body['interpretations']==[{'phrase':'clients','meaning':'the Customer table','source':'built_in'}]
    assert shop('How many users are there?')['interpretations']==[{'phrase':'users','meaning':'the Customer table','source':'built_in'}]
    asked=shop('How many patrons are there?')
    assert asked['status']=='clarification_required' and asked['unknown_words']==['patrons']


def test_taught_words_answer_and_are_reported(shop):
    assert shop('Total turnover from big spenders in the States')['status']=='clarification_required'
    saved=shop.teach({'phrase':'turnover','table':'SalesOrder','column':'NetAmt'},
        {'phrase':'big spenders','table':'Customer','column':'LoyaltyTier','value':'gold'},
        {'phrase':'the States','table':'Customer','column':'Country','value':'US'},
        {'phrase':'deals','table':'SalesOrder'})
    assert saved.status_code==200 and saved.json()['version']==1
    body=shop('Total turnover from big spenders in the States')
    assert values(body)==[[105]]
    assert [i['meaning'] for i in body['interpretations']]==['SalesOrder.NetAmt','Customer.LoyaltyTier = gold','Customer.Country = US']
    assert values(shop('How many deals are there?'))==[[4]]
    # Quoted text is data; it is never renamed.
    assert '"deals"' in shop.client.post('/api/query',json={'question':'Count sales orders where order status is "deals"'}).text.replace('\\"','"').replace("'deals'",'"deals"')


def test_taught_value_outside_samples_binds_to_its_field(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.executemany("INSERT INTO Customer VALUES(?,?,'basic',1)",[(100+i*2+j,f'C{i:03}') for i in range(60) for j in (0,1)])
        db.execute("INSERT INTO Customer VALUES(999,'Zed','basic',1)")
        db.commit()
    assert shop.teach({'phrase':'home market','table':'Customer','column':'Country','value':'Zed'}).status_code==200
    assert values(shop('Count customers in home market'))==[[1]]


@pytest.mark.parametrize('term,reason',[
    ({'phrase':'total','table':'Customer'},'already has a meaning'),
    ({'phrase':'retention','table':'Customer'},'already has a meaning'),
    ({'phrase':'customers','table':'SalesOrder'},'already the name'),
    ({'phrase':'shoppers','table':'Nope'},'no table'),
    ({'phrase':'shoppers','table':'Customer','column':'Nope'},'no column'),
    ({'phrase':'vip','table':'Customer','column':'LoyaltyTier','value':'platinum'},'no value'),
])
def test_unusable_terms_are_rejected(shop,term,reason):
    response=shop.teach(term)
    assert response.status_code==422 and reason in response.json()['detail']


def test_conflicting_or_malformed_saves_change_nothing(shop):
    shoppers={'phrase':'shoppers','table':'Customer'}
    assert shop.teach(shoppers,{'phrase':'Shopper','table':'SalesOrder'}).status_code==422
    assert shop.teach({'phrase':'x"; DROP','table':'Customer'}).status_code==422
    assert shop.teach({'phrase':'vip','table':'Customer','value':'gold'}).status_code==422
    assert shop.teach(shoppers).status_code==200
    assert shop.teach(shoppers,version=0).status_code==409
    assert shop.teach(shoppers,database='test.db').status_code==409
    assert shop.teach(shoppers,fingerprint='0'*64).status_code==409
    assert shop.client.get('/api/context').json()['version']==1


def test_vocabulary_is_per_database_and_stops_when_the_schema_changes(shop):
    before=shop.path.read_bytes()
    assert shop.teach({'phrase':'patrons','table':'Customer'}).status_code==200
    assert shop.path.read_bytes()==before
    assert values(shop('How many patrons are there?'))==[[3]]
    shop.client.post('/api/databases/activate',json={'name':'test.db'})
    assert shop.client.get('/api/context').json()['terms']==[]
    shop.client.post('/api/databases/activate',json={'name':'shop.db'})
    with closing(sqlite3.connect(shop.path)) as db:
        db.execute('ALTER TABLE Customer ADD COLUMN Notes TEXT')
    current=shop.client.get('/api/context').json()
    assert current['stale'] and len(current['terms'])==1
    assert shop('How many patrons are there?')['status']=='clarification_required'
    assert shop.teach(*current['terms']).json()['stale'] is False
    assert values(shop('How many patrons are there?'))==[[3]]


def test_unreadable_vocabulary_is_reported_not_ignored(shop):
    shop.teach({'phrase':'shoppers','table':'Customer'})
    next((shop.path.parent/'.veyra-context').glob('*.json')).write_text('{broken')
    response=shop.client.post('/api/query',json={'question':'How many customers are there?'})
    assert response.status_code==422 and 'vocabulary' in response.json()['detail']


def test_other_websites_cannot_edit_vocabulary(shop):
    body=shop.client.get('/api/context').json()
    response=shop.client.post('/api/context',json={k:body[k] for k in ('database','fingerprint','version','terms')},headers={'Origin':'https://evil.example'})
    assert response.status_code==403


def test_dead_ends_offer_questions_that_run(shop):
    body=shop('Count custmers by loyalty tier')
    assert body['unknown_words']==['custmers']
    assert body['suggestions'][0]=='Count customer by loyalty tier'
    for suggestion in body['suggestions']:
        assert 'rows' in shop(suggestion)


def test_free_text_columns_are_not_sampled(shop):
    with closing(sqlite3.connect(shop.path)) as db:
        db.execute('CREATE TABLE Ticket(TicketId INTEGER PRIMARY KEY,ReplyLabel TEXT)')
        db.executemany('INSERT INTO Ticket(ReplyLabel) VALUES(?)',[(f'private note {i}',) for i in range(80)])
        db.commit()
    assert 'private note' not in shop.client.get('/api/schema').text
