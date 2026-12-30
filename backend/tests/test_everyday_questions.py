"""Everyday questions against hand-written SQL. A wrong answer is worse than asking."""
from contextlib import closing
import random
import sqlite3
from statistics import median

import pytest


def build(path):
    """An online shop under its own names, with two years of data and empty cells."""
    rng = random.Random(7)
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''CREATE TABLE customers(id INTEGER PRIMARY KEY,full_name TEXT,country TEXT,plan TEXT,created_at TEXT);
          CREATE TABLE products(product_id INTEGER PRIMARY KEY,title TEXT,category TEXT,price REAL);
          CREATE TABLE orders(order_id INTEGER PRIMARY KEY,customer_id INTEGER REFERENCES customers(id),product_id INTEGER REFERENCES products(product_id),status TEXT,amount REAL,ordered_at TEXT);
          CREATE TABLE events(id INTEGER PRIMARY KEY,customer_id INTEGER REFERENCES customers(id),event_type TEXT,happened_at TEXT);''')
        for i in range(1, 121):
            db.execute('INSERT INTO customers VALUES(?,?,?,?,?)', (i, f'Name {i}', rng.choice(['US', 'CA', 'GB', 'DE', None]), rng.choice(['free', 'pro']), f'{rng.choice([2024, 2025])}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}'))
        for i in range(1, 9):
            db.execute('INSERT INTO products VALUES(?,?,?,?)', (i, f'Thing {i}', rng.choice(['books', 'toys', 'garden']), 5.5 * i))
        for i in range(1, 401):
            year, month = rng.choice([(2024, rng.randint(1, 12)), (2025, rng.randint(1, 6))])
            db.execute('INSERT INTO orders VALUES(?,?,?,?,?,?)', (i, rng.randint(1, 90), rng.randint(1, 8), rng.choice(['paid', 'paid', 'refunded', 'pending', None]), round(rng.uniform(3, 200), 2), f'{year}-{month:02d}-{rng.randint(1, 28):02d}T{rng.randint(0, 23):02d}:30:00'))
        for i in range(1, 501):
            db.execute('INSERT INTO events VALUES(?,?,?,?)', (i, rng.randint(1, 100), rng.choice(['login', 'search', 'share']), f'2025-{rng.randint(1, 6):02d}-{rng.randint(1, 28):02d}T08:00:00'))
        db.commit()


@pytest.fixture
def shop(client, database):
    path = database.parent / 'shop.db'
    build(path)
    client.post('/api/databases/activate', json={'name': 'shop.db'})

    def ask(question, **options):
        return client.post('/api/query', json={'question': question, **options}).json()

    def truth(sql):
        with closing(sqlite3.connect(path)) as db:
            return db.execute(sql).fetchall()
    ask.truth, ask.client, ask.path = truth, client, path
    return ask


def same(rows, expected):
    clean = lambda table: sorted([[round(v, 2) if isinstance(v, float) else v for v in row] for row in table], key=str)
    return clean([list(r.values()) for r in rows]) == clean(expected)


JOIN = 'FROM orders o JOIN customers c ON c.id=o.customer_id'
ANSWERS = [
    # Casual words, where one table or column can be meant. Each is shown as a reading.
    ('revenue from orders over 50', 'SELECT SUM(amount) FROM orders WHERE amount>50'),
    ('revenue', 'SELECT SUM(amount) FROM orders'),
    ('how much money did we make in 2024 from US customers', f"SELECT SUM(amount) {JOIN} WHERE country='US' AND ordered_at LIKE '2024%'"),
    ('sales trend', "SELECT strftime('%Y-%m',ordered_at),SUM(amount) FROM orders GROUP BY 1"),
    ('how many folks have signed up', 'SELECT COUNT(*) FROM customers'),
    ('gimme the headcount of customers', 'SELECT COUNT(*) FROM customers'),
    ('who spends the most', f'SELECT c.id,SUM(amount) {JOIN} GROUP BY 1 ORDER BY 2 DESC LIMIT 10'),
    ('where do most of our customers live', 'SELECT country,COUNT(*) FROM customers GROUP BY 1'),
    ('how many shoppers placed an order in 2025', "SELECT COUNT(DISTINCT customer_id) FROM orders WHERE ordered_at LIKE '2025%'"),
    ('number of people in Canada', "SELECT COUNT(*) FROM customers WHERE country='CA'"),
    ('customers that bought nothing', 'SELECT * FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)'),
    ('how many refunds did we have', "SELECT COUNT(*) FROM orders WHERE status='refunded'"),
    ('which month was best for sales', "SELECT strftime('%Y-%m',ordered_at),SUM(amount) FROM orders GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('total amount', 'SELECT SUM(amount) FROM orders'),
    ('amount in 2024', "SELECT SUM(amount) FROM orders WHERE ordered_at LIKE '2024%'"),
    ('amount in August', "SELECT SUM(amount) FROM orders WHERE ordered_at LIKE '2024-08%'"),  # Only 2024 has an August.
    ('amount from orders over 50', 'SELECT SUM(amount) FROM orders WHERE amount>50'),
    ('orders over 150', 'SELECT * FROM orders WHERE amount>150'),
    ('orders with amount under 10', 'SELECT * FROM orders WHERE amount<10'),
    ('orders between 50 and 100', 'SELECT * FROM orders WHERE amount BETWEEN 50 AND 100'),
    ('number of orders above $100', 'SELECT COUNT(*) FROM orders WHERE amount>100'),
    ('average amount per order', 'SELECT AVG(amount) FROM orders'),
    ('amount per order', 'SELECT AVG(amount) FROM orders'),
    ('amount per order in 2024', "SELECT AVG(amount) FROM orders WHERE ordered_at LIKE '2024%'"),
    ('average order value', 'SELECT AVG(amount) FROM orders'),
    ('average order value by country', f'SELECT c.country, AVG(amount) {JOIN} GROUP BY 1'),
    ('median order value', 'SELECT AVG(amount) FROM (SELECT amount FROM orders ORDER BY amount LIMIT 2 OFFSET 199)'),
    ('max amount', 'SELECT MAX(amount) FROM orders'),
    ('smallest amount for paid orders', "SELECT MIN(amount) FROM orders WHERE status='paid'"),
    ('orders by status', 'SELECT status, COUNT(*) FROM orders GROUP BY 1'),
    ('orders per country', f'SELECT c.country, COUNT(*) {JOIN} GROUP BY 1'),
    ('customers by country and plan', 'SELECT country, plan, COUNT(*) FROM customers GROUP BY 1,2'),
    ('total orders', 'SELECT COUNT(*) FROM orders'),
    ('customers not from US', "SELECT * FROM customers WHERE country IS NOT 'US'"),
    ('how many customers are not from the US or Canada', "SELECT COUNT(*) FROM customers WHERE country IS NULL OR country NOT IN ('US','CA')"),
    ('how many customers from US, CA or GB', "SELECT COUNT(*) FROM customers WHERE country IN ('US','CA','GB')"),
    ('number of customers in the United Kingdom', "SELECT COUNT(*) FROM customers WHERE country='GB'"),
    ('total amount excluding refunded orders', "SELECT SUM(amount) FROM orders WHERE status IS NOT 'refunded'"),
    ('amount by country excluding refunded', f"SELECT c.country, SUM(amount) {JOIN} WHERE status IS NOT 'refunded' GROUP BY 1"),
    ('total amount for paid or pending orders', "SELECT SUM(amount) FROM orders WHERE status IN ('paid','pending')"),
    ('total amount not in US', "SELECT SUM(amount) FROM orders o LEFT JOIN customers c ON c.id=o.customer_id WHERE c.country IS NOT 'US'"),
    ('orders with no status', 'SELECT * FROM orders WHERE status IS NULL'),
    ('how many orders without a status', 'SELECT COUNT(*) FROM orders WHERE status IS NULL'),
    ('customers who never ordered', 'SELECT * FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)'),
    ("how many customers haven't bought anything", 'SELECT COUNT(*) FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)'),
    ('how many customers purchased', 'SELECT COUNT(DISTINCT customer_id) FROM orders'),
    ('how many customers purchased more than once', 'SELECT COUNT(*) FROM (SELECT 1 FROM orders GROUP BY customer_id HAVING COUNT(*)>1)'),
    ('how many customers bought exactly once', 'SELECT COUNT(*) FROM (SELECT 1 FROM orders GROUP BY customer_id HAVING COUNT(*)=1)'),
    ('how many customers have more than 5 orders', 'SELECT COUNT(*) FROM (SELECT 1 FROM orders GROUP BY customer_id HAVING COUNT(*)>5)'),
    ('how many customers have at least 3 paid orders', "SELECT COUNT(*) FROM (SELECT 1 FROM orders WHERE status='paid' GROUP BY customer_id HAVING COUNT(*)>=3)"),
    ('how many customers have fewer than 3 orders', 'SELECT COUNT(*) FROM customers c WHERE (SELECT COUNT(*) FROM orders o WHERE o.customer_id=c.id)<3'),
    ('how many customers have more than 1 orders in 2025', "SELECT COUNT(*) FROM (SELECT 1 FROM orders WHERE ordered_at LIKE '2025%' GROUP BY customer_id HAVING COUNT(*)>1)"),
    ('how many US customers have orders over 100', f"SELECT COUNT(DISTINCT c.id) {JOIN} WHERE country='US' AND amount>100"),
    ('what percentage of customers purchased', 'SELECT ROUND(100.0*(SELECT COUNT(DISTINCT customer_id) FROM orders)/120,2),(SELECT COUNT(DISTINCT customer_id) FROM orders),120'),
    ('percentage of orders that were refunded', "SELECT ROUND(100.0*SUM(status IS 'refunded')/COUNT(*),2),SUM(status IS 'refunded'),COUNT(*) FROM orders"),
    ('what share of customers are from US', "SELECT ROUND(100.0*SUM(country IS 'US')/COUNT(*),2),SUM(country IS 'US'),COUNT(*) FROM customers"),
    ('average orders per customer', 'SELECT 400/120.0,400,120'),
    ('average amount per customer', 'SELECT SUM(amount)/120,SUM(amount),120 FROM orders'),
    ('average orders per customer in 2025', "SELECT COUNT(*)/120.0,COUNT(*),120 FROM orders WHERE ordered_at LIKE '2025%'"),
    ('compare amount in March 2024 vs April 2024', "SELECT 'March 2024',SUM(amount) FROM orders WHERE ordered_at LIKE '2024-03%' UNION ALL SELECT 'April 2024',SUM(amount) FROM orders WHERE ordered_at LIKE '2024-04%'"),
    ('orders in 2024 vs 2025', "SELECT '2024',COUNT(*) FROM orders WHERE ordered_at LIKE '2024%' UNION ALL SELECT '2025',COUNT(*) FROM orders WHERE ordered_at LIKE '2025%'"),
    ('amount in Q1 2025', "SELECT SUM(amount) FROM orders WHERE ordered_at>='2025-01' AND ordered_at<'2025-04'"),
    ('orders between March 1 and March 15 2025', "SELECT * FROM orders WHERE DATE(ordered_at) BETWEEN '2025-03-01' AND '2025-03-15'"),
    ('how many orders between 2025-03-01 and 2025-03-15', "SELECT COUNT(*) FROM orders WHERE DATE(ordered_at) BETWEEN '2025-03-01' AND '2025-03-15'"),
    ('last 5 orders', 'SELECT * FROM orders ORDER BY ordered_at DESC, order_id DESC LIMIT 5'),
    ('latest paid order', "SELECT * FROM orders WHERE status='paid' ORDER BY ordered_at DESC, order_id DESC LIMIT 1"),
    ('first 3 orders', 'SELECT * FROM orders ORDER BY ordered_at, order_id LIMIT 3'),
    ('top 3 customers by amount', f'SELECT c.id,SUM(amount) {JOIN} GROUP BY 1 ORDER BY 2 DESC LIMIT 3'),
    ('top 3 clients by number of orders in 2025', f"SELECT c.id,COUNT(*) {JOIN} WHERE ordered_at LIKE '2025%' GROUP BY 1 ORDER BY 2 DESC,1 LIMIT 3"),
    ('new customers per month', "SELECT strftime('%Y-%m',created_at),COUNT(*) FROM customers GROUP BY 1"),
    ('new customers in 2025', "SELECT * FROM customers WHERE created_at LIKE '2025%'"),
    ('how many countries do we have', 'SELECT COUNT(DISTINCT country) FROM customers'),
    ('how many categories', 'SELECT COUNT(DISTINCT category) FROM products'),
    ('how many logins', "SELECT COUNT(*) FROM events WHERE event_type='login'"),
    ('most common event', "SELECT event_type,COUNT(*) FROM events GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('how many active customers in May 2025', "SELECT COUNT(DISTINCT customer_id) FROM events WHERE happened_at LIKE '2025-05%'"),
    ('amount for customer 7', 'SELECT SUM(amount) FROM orders WHERE customer_id=7'),
    ('amount by category', 'SELECT category,SUM(amount) FROM orders JOIN products USING(product_id) GROUP BY 1'),
    ('customers who signed up in 2025 and purchased', "SELECT * FROM customers WHERE created_at LIKE '2025%' AND id IN (SELECT customer_id FROM orders)"),
    ('how many customers from US who never ordered', "SELECT COUNT(*) FROM customers WHERE country='US' AND id NOT IN (SELECT customer_id FROM orders)"),
    ('how many pro customers purchased in 2025', "SELECT COUNT(*) FROM customers WHERE plan='pro' AND id IN (SELECT customer_id FROM orders WHERE ordered_at LIKE '2025%')"),
]


@pytest.mark.parametrize('question,sql', ANSWERS, ids=[q for q, _ in ANSWERS])
def test_answers_match_handwritten_sql(shop, question, sql):
    body = shop(question)
    if sql is None:
        assert body.get('status') == 'clarification_required'
    else:
        assert 'rows' in body, body
        assert same(body['rows'], shop.truth(sql)), (body['sql'], body['rows'][:3])


@pytest.mark.parametrize('question', [
    'amount in March',                                  # Two years have a March.
    'customers from US or paid',                        # Values of different fields.
    'orders not from Atlantis',
    'percentage of customers who like pizza',
    'average price per customer',                       # A price is not spread over people.
    'how many active customers',                        # No period.
    'customers who never shared',
    'customers who ordered books',
    'customers who ordered in March',
    'how many customers purchased more than once in total last fortnight',
    'top 5 customers',
    'total price of orders',
    'amount growth',
    'latest amount',
    'order value of refunds last leap year',
    'how many orders were not',
    'how many customers without paid status',
    'average orders per customer per month',
    'customers with more than 3 books',
    'orders under customer 5 or 6',
    'amount from customers over 50',
    'new orders',
    'profit',
    'revenue per employee',
    'how much did we make on refunds and orders',
    'who spends the least',
    'compare paid and refunded',
    'how many customers did not order more than twice',
])
def test_unclear_questions_ask(shop, question):
    body = shop(question)
    assert body.get('status') == 'clarification_required', (body.get('sql'), body.get('interpretations'))


# These were declined until a plan could hold them. The figures are checked, not just the reply.
def test_questions_that_used_to_be_declined_are_right(shop):
    assert same(shop('how many orders not refunded and not pending')['rows'], shop.truth("SELECT COUNT(*) FROM orders WHERE status IS NULL OR status NOT IN ('refunded','pending')"))
    assert same(shop('orders not refunded and not pending')['rows'], shop.truth("SELECT COUNT(*) FROM orders WHERE status IS NULL OR status NOT IN ('refunded','pending')"))
    share = shop('percentage of refunded orders')
    assert round(share['rows'][0]['share_percent'], 6) == round(shop.truth("SELECT 100.0*SUM(status IS 'refunded')/COUNT(*) FROM orders")[0][0], 6)
    assert 'of 400' in share['answer']  # Out of what is said, not assumed silently.
    amounts = {}
    for country, amount in shop.truth(f'SELECT c.country, amount {JOIN} WHERE amount IS NOT NULL'):
        amounts.setdefault(country, []).append(amount)
    assert same(shop('median order value by country')['rows'], [[c, median(v)] for c, v in amounts.items()])
    grouped = shop('amount in March 2024 vs April 2024 by country')
    truth = {c: (a, b) for c, a, b in shop.truth(f"SELECT c.country, SUM(CASE WHEN ordered_at LIKE '2024-03%' THEN amount END), SUM(CASE WHEN ordered_at LIKE '2024-04%' THEN amount END) {JOIN} WHERE ordered_at LIKE '2024-03%' OR ordered_at LIKE '2024-04%' GROUP BY 1")}
    got = {r['country']: tuple(v for k, v in r.items() if k.startswith('sum_'))[:2] for r in grouped['rows']}
    assert got.keys() == truth.keys() and all(abs((x or 0) - (y or 0)) < .01 for c in truth for x, y in zip(got[c], truth[c]))


def test_a_month_means_the_one_in_the_data(shop):
    body = shop('orders in August')
    assert {r['ordered_at'][:7] for r in body['rows']} == {'2024-08'}
    assert {'phrase': 'August', 'meaning': 'August 2024, the only one in this data', 'source': 'built_in'} in body['interpretations']
    body = shop('orders in March')
    assert '2024 and 2025' in body['message']
    assert body['suggestions'][:2] == ['orders in March 2025', 'orders in March 2024']


def test_an_empty_answer_says_which_dates_exist(shop):
    assert 'orders.ordered_at runs from 2024-01-' in shop('orders in the last 7 days')['explanation']


def test_questions_with_a_dashboard_are_pointed_there(shop):
    assert shop('What is our retention?')['page'] == 'product-analytics'
    assert shop('Why did amount drop?')['page'] == 'investigations'
    assert shop('hello')['suggestions']


def test_headings_are_readable(shop):
    assert shop('amount by country')['labels'] == {'dimension': 'Country', 'sum_amount': 'Total amount'}
    assert shop('orders by month')['labels'] == {'dimension': 'Month', 'record_count': 'Number of orders'}


def test_a_condition_the_data_cannot_express_is_never_dropped(shop):
    from app.database.schema import SchemaCatalog
    from app.database.sqlite import SQLiteAdapter
    from app.query_engine.everyday import plan_question
    adapter = SQLiteAdapter(shop.path)
    catalog = SchemaCatalog(adapter.discover_schema(), adapter.profile_values(sample_limit=50))
    changed = [q + extra for q, _ in ANSWERS for extra in (' for left-handed people', ' in Paris', ' excluding weekends', ' if they churned', ' except the largest')]
    changed += [f'estimated {q}' for q, _ in ANSWERS]
    assert [q for q in changed if plan_question(q, catalog).result.sql] == []
