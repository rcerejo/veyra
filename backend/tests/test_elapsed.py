"""The time between two events. Every figure is worked out by hand-written SQL that shares nothing with Veyra's."""
import sqlite3
from contextlib import closing

import pytest

from test_commerce_questions import built, shop  # noqa: F401
from test_second_domain import clinic, data, right  # noqa: F401

DAYS = 'JULIANDAY(d)-JULIANDAY(signup_date)'


def first(where='1', table='orders', date='order_date', kind='customer_id'):
    return f'(SELECT {kind}, MIN({date}) d FROM {table} WHERE {where} GROUP BY 1) JOIN customers USING(customer_id)'


def middle(inner):
    return f'SELECT AVG(g) FROM (SELECT g, ROW_NUMBER() OVER (ORDER BY g) r, COUNT(*) OVER () n FROM ({inner})) WHERE r IN ((n+1)/2,(n+2)/2)'


ANY = f'SELECT AVG({DAYS}) FROM {first()}'
REFUND = 'refunds JOIN orders USING(order_id) JOIN customers USING(customer_id)'
SINCE = 'AVG(JULIANDAY(refund_date)-JULIANDAY(order_date))'
SHOP = [
    *[(q, ANY) for q in ('What is the average number of days between signup and first order?', 'Average time from signup to first order', 'How long does it take customers to place their first order?',
        'On average, how many days pass between signing up and the first order?', 'How soon after signing up do customers place their first order?', 'time to first order',
        "average gap between a customer's signup and their first order", 'How many days does it take from signup until the first order on average', 'Average days to the first order after signup',
        'How long, on average, between a customer signing up and placing their first order?', 'Average signup to first order time in days')],
    ('Average days from signup to first order by segment', f'SELECT segment, AVG({DAYS}) FROM {first()} GROUP BY 1'),
    ('Average days from signup to first order by region for enterprise customers', f"SELECT region, AVG({DAYS}) FROM {first()} WHERE segment='Enterprise' GROUP BY 1"),
    ('Average days from signup to first order not in the West', f"SELECT AVG({DAYS}) FROM {first()} WHERE region<>'West'"),
    ('Average days from signup to first order for customers who signed up in 2025', f"SELECT AVG({DAYS}) FROM {first()} WHERE signup_date LIKE '2025%'"),
    ('Average days from signup to first order by month', f"SELECT SUBSTR(signup_date,1,7), AVG({DAYS}) FROM {first()} GROUP BY 1"),
    ('Average days from signup to first completed order', f"SELECT AVG({DAYS}) FROM {first(repr('completed') + '=status')}"),
    ('Average days from signup to first purchase', f"SELECT AVG({DAYS}) FROM {first(repr('completed') + '=status')}"),
    ('Average days from signup to first cancelled order', f"SELECT AVG({DAYS}) FROM {first(repr('cancelled') + '=status')}"),
    ('Median days from signup to first order', middle(f'SELECT {DAYS} g FROM {first()}')),
    ('Longest time between signup and first order', f'SELECT MAX({DAYS}) FROM {first()}'),
    ('Shortest time between signup and first order', f'SELECT MIN({DAYS}) FROM {first()}'),
    ('Which segment takes the longest to place their first order?', f'SELECT segment, AVG({DAYS}) FROM {first()} GROUP BY 1 ORDER BY 2 DESC LIMIT 1'),
    ('Which region has the shortest average time between signup and first order?', f'SELECT region, AVG({DAYS}) FROM {first()} GROUP BY 1 ORDER BY 2 LIMIT 1'),
    ('Regions with average days from signup to first order over 42', f'SELECT region, AVG({DAYS}) FROM {first()} GROUP BY 1 HAVING AVG({DAYS})>42'),
    ('How many customers took more than 30 days to place their first order?', f'SELECT COUNT(*) FROM {first()} WHERE {DAYS}>30'),
    ('Average days from signup to first order for customers with more than 3 orders', f'SELECT AVG({DAYS}) FROM {first()} WHERE customer_id IN (SELECT customer_id FROM orders GROUP BY 1 HAVING COUNT(*)>3)'),
    ('Average days from signup to first refund', "SELECT AVG(JULIANDAY(d)-JULIANDAY(signup_date)) FROM (SELECT customer_id, MIN(refund_date) d FROM refunds JOIN orders USING(order_id) GROUP BY 1) JOIN customers USING(customer_id)"),
    ('Average days between order and refund', f'SELECT {SINCE} FROM {REFUND}'),
    *[(q, f'SELECT {SINCE} FROM {REFUND}') for q in ('How many days does it usually take to refund an order?', 'How long do refunds take on average?')],
    ('Average refund delay in days by region', f'SELECT region, {SINCE} FROM {REFUND} GROUP BY 1'),
    ('What is the longest anyone waited between ordering and being refunded?', f'SELECT MAX(JULIANDAY(refund_date)-JULIANDAY(order_date)) FROM {REFUND}'),
    ('Which customer waited the longest for their first order?', f'SELECT customer_name, {DAYS} FROM {first()} ORDER BY 2 DESC LIMIT 1'),
    ('Average time from order to refund by reason', f'SELECT reason, {SINCE} FROM {REFUND} GROUP BY 1'),
    ('Average days between order and refund for orders in 2025', f"SELECT {SINCE} FROM {REFUND} WHERE order_date LIKE '2025%'"),
    ('How many days is it from order to refund in the West', f"SELECT {SINCE} FROM {REFUND} WHERE region='West'"),
]


def test_shop_figures_are_the_ones_worked_out_by_hand(shop):
    wrong = []
    for question, sql in SHOP:
        body = shop(question)
        if not right(body, shop.truth(sql)) or body['reading']['doubts']:
            wrong.append((question, body.get('message'), body.get('sql'), body.get('rows', [])[:2], shop.truth(sql)[:2], body.get('reading')))
    assert not wrong


VISIT = '(SELECT patient_id, MIN(visit_date) d FROM visits GROUP BY 1) JOIN patients USING(patient_id)'


@pytest.mark.parametrize('question,sql', [
    ('Average days from registration to first visit', f'SELECT AVG(JULIANDAY(d)-JULIANDAY(registered_on)) FROM {VISIT}'),
    ('How long do patients wait for their first visit?', f'SELECT AVG(JULIANDAY(d)-JULIANDAY(registered_on)) FROM {VISIT}'),
    ('Average days between registering and first visit by insurer', f'SELECT insurer, AVG(JULIANDAY(d)-JULIANDAY(registered_on)) FROM {VISIT} GROUP BY 1'),
    ('Average time between visit and bill by specialty', 'SELECT specialty, AVG(JULIANDAY(billed_on)-JULIANDAY(visit_date)) FROM bills JOIN visits USING(visit_id) JOIN doctors USING(doctor_id) GROUP BY 1'),
    ('Median days from bill to payment', middle('SELECT JULIANDAY(paid_on)-JULIANDAY(billed_on) g FROM bill_payments JOIN bills USING(bill_id)')),
    ('Average days from visit to payment', 'SELECT AVG(JULIANDAY(paid_on)-JULIANDAY(visit_date)) FROM bill_payments JOIN bills USING(bill_id) JOIN visits USING(visit_id)'),
])
def test_clinic_figures_are_the_ones_worked_out_by_hand(clinic, question, sql):
    body = clinic(question)
    assert right(body, clinic.truth(sql)), (body.get('message'), body.get('sql'), body.get('rows', [])[:2])
    assert not body['reading']['doubts']


@pytest.fixture
def plain(client, database):
    """A file nobody described, with clock times, three dates on one row, a cancelled order and one placed before signing up."""
    path = database.parent / 'plain.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""CREATE TABLE customers(customer_id INTEGER PRIMARY KEY, country TEXT, created_at TEXT);
            CREATE TABLE orders(order_id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(customer_id), total REAL, status TEXT, ordered_at TEXT, shipped_at TEXT, delivered_at TEXT);
            INSERT INTO customers VALUES(1,'US','2025-01-01 22:00:00'),(2,'CA','2025-01-10 08:00:00'),(3,'US','2025-03-01 08:00:00'),(4,'CA','2025-02-05 08:00:00');
            INSERT INTO orders VALUES(1,1,10,'paid','2025-01-05 09:00:00','2025-01-07 01:00:00','2025-01-09 01:00:00'),(2,1,20,'paid','2025-02-05','2025-02-06',NULL),
                (3,2,5,'cancelled','2025-01-25',NULL,NULL),(4,3,5,'paid','2025-02-27','2025-02-28','2025-03-02'),(5,2,5,'paid','2025-02-25','2025-02-28','2025-03-08');""")
        db.commit()
    client.post('/api/databases/activate', json={'name': 'plain.db'})
    return lambda question: client.post('/api/query', json={'question': question}).json()


@pytest.mark.parametrize('question,days', [
    ('average days between signup and first order', (4 + 15 - 2) / 3),
    ('average days from signup to first paid order', (4 + 46 - 2) / 3),
    ('average days from order to shipment', (2 + 1 + 1 + 3) / 4),
    ('how long does it take to ship an order', (2 + 1 + 1 + 3) / 4),
    ('average delivery time', (4 + 3 + 11) / 3),
    ('how long does shipping take', (2 + 1 + 1 + 3) / 4),
    ('average days between shipping and delivery', (2 + 2 + 8) / 3),
    ('how long does delivery take after shipping', (2 + 2 + 8) / 3),
    ('median days from order date to delivery', 4),
])
def test_a_file_without_definitions_works_by_its_column_names(plain, question, days):
    body = plain(question)
    assert right(body, [(days,)]), (body.get('message'), body.get('sql'), body.get('rows'))
    assert not body['reading']['doubts']


def test_the_answer_says_who_is_not_in_it_and_what_runs_backwards(plain):
    body = plain('average days between signup and first order')
    assert '1 of 4 customers have no first order yet' in body['explanation']
    assert 'In 1 of the 3 counted, the second date is before the first' in body['answer']
    assert 'Each customer with a first order counts once' in body['definitions'][0]['description']


def test_the_number_left_out_is_the_one_counted_by_hand(shop):
    never, everyone = shop.truth("SELECT SUM(customer_id NOT IN (SELECT customer_id FROM orders)), COUNT(*) FROM customers WHERE segment='Enterprise' AND signup_date LIKE '2025%'")[0]
    assert never and f'{never} of {everyone} customers have no first order yet' in shop('Average days between signup and first order for enterprise customers who signed up in 2025')['explanation']


def test_a_first_that_cannot_be_used_is_not_dropped(plain):
    for question in ('average days from first order to delivery', 'average days from order to first delivery'):
        assert plain(question)['status'] == 'clarification_required'


def test_a_count_of_people_reads_as_people(shop):
    count = shop.truth(f'SELECT COUNT(*) FROM {first()} WHERE {DAYS}>30')[0][0]
    assert shop('How many customers took more than 30 days to place their first order?')['answer'].startswith(f'{count} customers took more than 30 days from signup date to first order')


def test_hours_are_not_passed_off_as_zero_days(plain, database):
    with closing(sqlite3.connect(database.parent / 'plain.db')) as db:
        db.execute("UPDATE orders SET shipped_at=SUBSTR(ordered_at,1,10) || ' 23:00:00'")
        db.commit()
    assert 'cannot show hours' in plain('average days from order to shipment')['answer']


def test_one_row_with_only_one_date_is_left_out_and_said(plain):
    assert '1 of 5 orders have only one of the two dates' in plain('average days from order to shipment')['explanation']


@pytest.mark.parametrize('question,said,offer', [
    ('Average days between signup and order', 'many orders', 'Average days between signup and first order'),
    ('Average days from signup to first order in 2025', 'signup date or the first order date', 'Average days from signup to first order for customers who signed up in 2025?'),
    ('Average days between order and refund in 2025', 'order date or the refund date', 'Average days between order and refund for orders in 2025?'),
    ('What percentage of customers took over 30 days from signup to first order?', 'share', 'How many customers took over 30 days from signup to first order?'),
])
def test_what_has_two_readings_is_asked_with_a_question_that_works(shop, question, said, offer):
    body = shop(question)
    assert body['status'] == 'clarification_required' and said in body['message'] and offer in body['suggestions'], body
    assert 'rows' in shop(offer), shop(offer)


@pytest.mark.parametrize('question', [
    'Average days between orders', 'Average days between first and second order', 'Days from signup to last order', 'Average days from first order to first refund', 'Average days from first order to signup',
    'Total days between signup and first order', 'Average days from signup to first Software order', 'Average days from signup to first order by product category', 'Average days between signup and first login',
    'Average days from signup to first order without refunds', 'Average days from signup to first order over 1000', 'Revenue in the time between signup and first order', 'How many days had orders between January and March 2026?',
])
def test_what_it_cannot_measure_is_never_answered_with_something_else(shop, question):
    assert shop(question).get('status') == 'clarification_required', shop(question).get('sql')


def test_a_follow_up_keeps_the_measure_and_its_dates(shop):
    body = shop('Average days between signup and first order')
    body = shop('by segment', body['conversation'])
    assert right(body, shop.truth(f'SELECT segment, AVG({DAYS}) FROM {first()} GROUP BY 1'))
    body = shop('what about 2025?', body['conversation'])
    assert right(body, shop.truth(f"SELECT segment, AVG({DAYS}) FROM {first()} WHERE signup_date LIKE '2025%' GROUP BY 1"))
    assert 'signup date in 2025' in body['reading']['text'] and 'by signup date' in body['scope'][0]


def test_periods_are_compared_only_where_both_have_something(shop):
    body = shop('Average days between signup and first order for customers who signed up in 2026 vs 2025')
    now, before = (shop.truth(f"SELECT AVG({DAYS}) FROM {first()} WHERE signup_date LIKE '{y}%'")[0][0] for y in (2026, 2025))
    assert right(body, [(now, before, now - before)]) and 'still waiting are not counted yet' in body['explanation']
    for question in ('Average days between signup and first order for customers who signed up in 2025 vs 2024', 'Average order value in 2025 vs 2023'):
        body = shop(question)
        assert 'cannot be compared' in body['answer'] and body['rows'][0]['change'] is None  # It used to say an average rose from nothing.
    assert right(shop('Revenue in 2025 vs 2023'), shop.truth("SELECT SUM(order_total), SUM(order_total) FROM orders WHERE status='completed' AND order_date LIKE '2025%'"))


def test_it_can_be_saved_as_a_definition_and_is_checked(shop, client):
    now = client.get('/api/context').json()
    metric = {'id': 'activation', 'name': 'Activation time', 'kind': 'elapsed', 'table': 'orders', 'column': 'order_date', 'date': 'customers.signup_date', 'first': True}

    def save(**changes):
        return client.post('/api/context', json={k: now[k] for k in ('database', 'fingerprint', 'version', 'terms', 'dimensions', 'segments')} | {'metrics': [*now['metrics'], metric | changes]})
    assert save(date='order_date').status_code == 422  # The first of what, for whom?
    assert save(column='missing').status_code == 422
    assert save(date=None).status_code == 422
    assert save().status_code == 200
    assert right(shop('Activation time by region'), shop.truth(f'SELECT region, AVG({DAYS}) FROM {first()} GROUP BY 1'))
    assert shop('Average days between signup and first order')['definitions'] == []  # The saved one has no description, and is the same measure.


def test_a_saved_row_filter_holds_on_both_sides(shop, client):
    now = client.get('/api/context').json()
    mappings = [{'role': 'users', 'table': 'customers', 'columns': {'user_id': 'customer_id', 'signup_date': 'signup_date'}, 'filters': [{'column': 'region', 'keep': 'except', 'values': ['West']}]},
        {'role': 'orders', 'table': 'orders', 'columns': {'user_id': 'customer_id', 'order_timestamp': 'order_date', 'revenue': 'order_total'}, 'filters': [{'column': 'status', 'keep': 'except', 'values': ['cancelled']}]}]
    saved = client.post('/api/context', json={k: now[k] for k in ('database', 'fingerprint', 'version', 'terms', 'metrics', 'dimensions', 'segments')} | {'mappings': mappings})
    assert saved.status_code == 200, saved.text
    body = shop('Average days between signup and first order')
    assert right(body, shop.truth(f"SELECT AVG({DAYS}) FROM {first(repr('cancelled') + '<>status')} WHERE region<>'West'")), (body.get('sql'), body.get('message'))
