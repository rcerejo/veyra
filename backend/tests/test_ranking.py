"""Rankings and calendar breakdowns must be exact, complete, or withheld."""
from contextlib import closing
import sqlite3

import pytest


@pytest.fixture
def ask(client,database):
    path=database.parent/'store.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
        CREATE TABLE customers(id INTEGER PRIMARY KEY,country TEXT,age INTEGER);
        CREATE TABLE orders(order_id INTEGER PRIMARY KEY,customer_id INTEGER REFERENCES customers,placed_at TEXT,
          sales_channel TEXT,revenue REAL,rating INTEGER);
        INSERT INTO customers VALUES(1,'US',30),(2,'US',50),(3,'CA',40),(4,NULL,20),(5,'DE',60);
        INSERT INTO orders VALUES
          (1,1,'2026-01-05T10:00:00','web',10,5),(2,1,'2026-02-02T10:00:00','web',20,1),
          (3,2,'2026-02-03T10:00:00','store',30,4),(4,3,'2026-02-08T10:00:00','web',25,3),
          (5,4,'2026-02-09T10:00:00','web',500,2),(6,3,'2025-12-31T10:00:00','store',5,5),
          (7,NULL,'2026-03-01T10:00:00',NULL,NULL,1);
        ''')
        db.commit()
    assert client.post('/api/databases/activate',json={'name':'store.db'}).status_code==200

    def run(question):
        response=client.post('/api/query',json={'question':question})
        assert response.status_code==200,response.text
        return response.json()
    return run


def rows(body):
    assert 'rows' in body,body
    return [list(r.values()) for r in body['rows']]


@pytest.mark.parametrize('question,expected',[
    ('Top 2 customers by revenue',[[4,500],[1,30]]),
    ('top two customers by number of orders',[[1,2],[3,2]]),
    # Customer 4 has no country, which is not US.
    ('Top 5 customers by revenue excluding US',[[4,500],[3,30]]),
    ('Top 5 US customers by revenue',[[1,30],[2,30]]),
    ('Top 5 customers in the US by revenue in February 2026',[[2,30],[1,20]]),
    # A customer without a country is not a winning country.
    ('Which country has the most customers?',[['US',2]]),
    ('Which country has the highest revenue?',[['US',60]]),
    ('Top 3 countries by average revenue',[['US',20],['CA',15]]),
    ('Which country has the most orders in 2025?',[['CA',1]]),
    ('What is the most common sales channel?',[['web',4]]),
    ('Which channel brings the most revenue?',[['web',555]]),
    ('Customers with the most orders in January 2026',[[1,1]]),
    ('Bottom 2 countries by customers',[['CA',1],['DE',1]]),
    # Rows of the ranked table itself; the blank amount never wins a lowest-first list.
    ('Top 2 orders by revenue',[[5,4,'2026-02-09T10:00:00','web',500,2],[3,2,'2026-02-03T10:00:00','store',30,4]]),
    ('Lowest 1 orders by revenue',[[6,3,'2025-12-31T10:00:00','store',5,5]]),
    ('Which month had the highest revenue?',[['2026-02',575]]),
    ('Top 2 months by number of orders',[['2026-02',4],['2025-12',1]]),
    # Calendar breakdowns read in time order.
    ('Count orders by day',[['2025-12-31',1],['2026-01-05',1],['2026-02-02',1],['2026-02-03',1],['2026-02-08',1],['2026-02-09',1],['2026-03-01',1]]),
    ('Orders per month',[['2025-12',1],['2026-01',1],['2026-02',4],['2026-03',1]]),
    ('Weekly revenue in February 2026',[['2026-02-02',75],['2026-02-09',500]]),
    ('Monthly revenue by sales channel in 2026',[['2026-01','web',10],['2026-02','store',30],['2026-02','web',545],['2026-03',None,None]]),
    ('Total revenue by year',[['2025',5],['2026',585]]),
])
def test_answers(ask,question,expected):
    assert rows(ask(question))==expected


@pytest.mark.parametrize('question',[
    'Top 5 customers',
    'Which country is best?',
    'Top 5 customers by revenue and orders',
    'Top 5 customers by revenue or orders',
    'Top 5 customers by revenue for vip members',
    'Top 5 customers by happiness',
    'Top 0 customers by revenue',
    'Top 5 customers by revenue, breaking ties by country',
    'Which customers have the fewest orders?',          # customer 5 has none and would be missing
    'Bottom 3 countries by customers in March 2026',
    'Which 2 countries have the lowest total revenue?',
    'Which country has the highest revenue per customer?',
    'Total revenue and orders by month',
    'Average number of orders by country',
    'Orders by day and month',
    'Weekly happiness',
])
def test_ambiguous_or_unsupported_rankings_ask(ask,question):
    assert ask(question).get('status')=='clarification_required'


def test_two_measures_stand_side_by_side(ask):
    # Order 7 has no customer and no revenue. It is still an order.
    assert rows(ask('Total revenue and average revenue')) == [[590, 590/6]]
    assert sorted(rows(ask('Total revenue and number of orders by country')), key=str) == [['CA', 30, 2], ['US', 60, 3], [None, 500, 2]]


def test_non_additive_measure_offers_total_or_average(ask):
    body=ask('Top 5 countries by rating')
    assert body['suggestions'][:2]==['Top 5 countries by total rating','Top 5 countries by average rating']
    assert rows(ask(body['suggestions'][1]))[0]==['CA',4]


def test_ties_at_the_cut_off_are_disclosed(ask):
    assert 'Others tie' in ask('Top 1 customers by number of orders')['explanation']
    assert 'Others tie' in ask('Top 2 customers by revenue')['explanation']
    assert 'Others tie' not in ask('Top 1 customers by revenue')['explanation']


def test_plural_without_a_number_shows_ten_and_singular_shows_one(ask):
    assert 'LIMIT 10' in ask('Top customers by revenue')['sql']
    assert 'LIMIT 1' == ask('Which customer has the most orders?')['sql'][-7:]
