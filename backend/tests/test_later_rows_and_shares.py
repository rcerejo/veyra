"""Gaps between orders, shares of people past a limit, and two measures at once.

Every figure is worked out by hand-written SQL that shares nothing with Veyra's.
"""
import pytest

from test_commerce_questions import built, shop  # noqa: F401
from test_elapsed import first, middle, plain  # noqa: F401
from test_second_domain import clinic, data, right  # noqa: F401

DAYS = 'JULIANDAY(d)-JULIANDAY(signup_date)'
# Hand SQL finds the next order by counting the ones before it, not with a window over dates.
PLACED = '(SELECT customer_id, order_date, status, ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY order_date, order_id) n FROM orders)'
PAID = PLACED.replace('FROM orders', "FROM orders WHERE status='completed'")


def gaps(rows=PLACED, where='1', columns=''):
    return f'SELECT {columns} JULIANDAY(b.order_date)-JULIANDAY(a.order_date) g FROM {rows} a JOIN {rows} b ON b.customer_id=a.customer_id AND b.n=a.n+1 JOIN customers c ON c.customer_id=a.customer_id WHERE {where}'


def nth(n, start='a.order_date', table=PLACED):
    return f'SELECT JULIANDAY(b.order_date)-JULIANDAY({start}) g FROM {table} a JOIN {table} b ON b.customer_id=a.customer_id AND b.n={n} JOIN customers c ON c.customer_id=a.customer_id WHERE a.n=1'


PEOPLE = '(SELECT COUNT(*) FROM customers)'
PER = "(SELECT customer_id, SUM(order_total) r, COUNT(*) n FROM orders WHERE status='completed' GROUP BY 1)"
SOON = "EXISTS(SELECT 1 FROM orders o WHERE o.customer_id=c.customer_id AND JULIANDAY(o.order_date)-JULIANDAY(c.signup_date) BETWEEN 0 AND {})"
SHOP = [
    *[(q, f'SELECT AVG(g) FROM ({gaps()})') for q in ('Average days between orders', 'What is the average number of days between orders?', 'average time between consecutive orders')],
    ('Average days between orders by region', f"SELECT region, AVG(g) FROM ({gaps(columns='region,')}) GROUP BY 1"),
    ('Median days between completed orders', middle(gaps(PAID))),
    ('Average days between orders starting in 2025', f"SELECT AVG(g) FROM ({gaps(where=repr('2025') + '=SUBSTR(a.order_date,1,4)')})"),
    ('Longest gap between orders', f'SELECT MAX(g) FROM ({gaps()})'),
    ('Average days between first and second order', f'SELECT AVG(g) FROM ({nth(2)})'),
    ('Average days from first order to third order', f'SELECT AVG(g) FROM ({nth(3)})'),
    ('Average days from signup to second order', f"SELECT AVG(g) FROM ({nth(2, 'c.signup_date')})"),
    ('Days from signup to last order', f"SELECT AVG(JULIANDAY(d)-JULIANDAY(signup_date)) FROM (SELECT customer_id, MAX(order_date) d FROM orders GROUP BY 1) JOIN customers USING(customer_id)"),
    ('Average days from first to last order', 'SELECT AVG(JULIANDAY(z)-JULIANDAY(a)) FROM (SELECT MIN(order_date) a, MAX(order_date) z FROM orders WHERE customer_id IS NOT NULL GROUP BY customer_id HAVING COUNT(*)>1)'),
    ('How many customers took over 30 days from first order to second order?', f'SELECT COUNT(*) FROM ({nth(2)}) WHERE g>30'),
    ('What percentage of customers took over 30 days from signup to first order?', f'SELECT 100.0*COUNT(*)/{PEOPLE}, COUNT(*), {PEOPLE} FROM {first()} WHERE {DAYS}>30'),
    ('What percentage of customers had revenue over 1000?', f'SELECT 100.0*COUNT(*)/{PEOPLE}, COUNT(*), {PEOPLE} FROM {PER} WHERE r>1000 AND customer_id IS NOT NULL'),
    ('What percentage of customers in the West had revenue over 1000 in 2026?', """SELECT 100.0*SUM(r>1000)/COUNT(*), SUM(r>1000), COUNT(*) FROM (SELECT c.customer_id,
        COALESCE((SELECT SUM(order_total) FROM orders o WHERE o.customer_id=c.customer_id AND status='completed' AND order_date LIKE '2026%'),0) r FROM customers c WHERE region='West')"""),
    *[(q, f'SELECT 100.0*SUM({SOON.format(30)})/COUNT(*), SUM({SOON.format(30)}), COUNT(*) FROM customers c') for q in ('What percentage of customers placed an order within 30 days of signing up?', 'What share of customers ordered within 30 days of signing up?')],
    ('What percentage of customers in the West placed an order within 4 weeks of signing up?', f"SELECT 100.0*SUM({SOON.format(28)})/COUNT(*), COUNT(*) FROM customers c WHERE region='West'"),
    ('What percentage of customers who signed up in 2025 placed an order within 30 days of signing up?', f"SELECT 100.0*SUM({SOON.format(30)})/COUNT(*), COUNT(*) FROM customers c WHERE signup_date LIKE '2025%'"),
    ('How many enterprise customers placed an order within 30 days of signing up?', f"SELECT SUM({SOON.format(30)}) FROM customers c WHERE segment='Enterprise'"),
    ('What percentage of enterprise customers had revenue over 1000?', f"SELECT 100.0*SUM(COALESCE(r,0)>1000)/COUNT(*), COUNT(*) FROM customers LEFT JOIN {PER} USING(customer_id) WHERE segment='Enterprise'"),
    ('How many West customers took over 30 days from signup to first order?', f"SELECT COUNT(*) FROM {first()} WHERE {DAYS}>30 AND region='West'"),
    ('How many customers and orders do we have', 'SELECT (SELECT COUNT(*) FROM customers), (SELECT COUNT(*) FROM orders)'),  # It used to count the customers that have orders.
    ('How many customers, orders and refunds in 2026', "SELECT (SELECT COUNT(*) FROM customers WHERE signup_date LIKE '2026%'), (SELECT COUNT(*) FROM orders WHERE order_date LIKE '2026%'), (SELECT COUNT(*) FROM refunds WHERE refund_date LIKE '2026%')"),
    ('How many customers have orders and refunds', 'SELECT COUNT(DISTINCT customer_id) FROM refunds JOIN orders USING(order_id)'),
    # A purchase is a completed order, as this workspace defines it.
    ('What is the typical time between purchases?', f'SELECT AVG(g) FROM ({gaps(PAID)})'),
    ("How long between a customer's first and second purchase", f'SELECT AVG(g) FROM ({nth(2, table=PAID)})'),
    ('What percentage of customers made a purchase within 30 days of signing up?', f"SELECT 100.0*SUM({SOON.format(30).replace('WHERE', "WHERE o.status='completed' AND")})/COUNT(*), COUNT(*) FROM customers c"),
    ('Average order value and number of refunds', "SELECT (SELECT AVG(order_total) FROM orders WHERE status='completed'), (SELECT COUNT(*) FROM refunds)"),
    ('Number of refunds and revenue in 2026', "SELECT (SELECT COUNT(*) FROM refunds WHERE refund_date LIKE '2026%'), (SELECT SUM(order_total) FROM orders WHERE status='completed' AND order_date LIKE '2026%')"),
    ('In 2026, revenue and number of refunds', "SELECT (SELECT COUNT(*) FROM refunds WHERE refund_date LIKE '2026%'), (SELECT SUM(order_total) FROM orders WHERE status='completed' AND order_date LIKE '2026%')"),
    ('Number of orders and number of customers by region', 'SELECT region, (SELECT COUNT(*) FROM orders JOIN customers x USING(customer_id) WHERE x.region=c.region), COUNT(*) FROM customers c GROUP BY 1'),
    ('Revenue, number of orders and number of refunds by region in 2026', """SELECT region, (SELECT SUM(order_total) FROM orders JOIN customers x USING(customer_id) WHERE x.region=c.region AND status='completed' AND order_date LIKE '2026%'),
        (SELECT COUNT(*) FROM orders JOIN customers x USING(customer_id) WHERE x.region=c.region AND order_date LIKE '2026%'),
        (SELECT COUNT(*) FROM refunds JOIN orders USING(order_id) JOIN customers x USING(customer_id) WHERE x.region=c.region AND refund_date LIKE '2026%') FROM customers c GROUP BY 1"""),
    ('Average days from signup to first order and number of orders by segment', f'SELECT segment, AVG({DAYS}), (SELECT COUNT(*) FROM orders JOIN customers x USING(customer_id) WHERE x.segment=customers.segment) FROM {first()} GROUP BY 1'),
]


def check(ask, questions):
    wrong = []
    for question, sql in questions:
        body = ask(question)
        if not right(body, ask.truth(sql)) or body['reading']['doubts']:
            wrong.append((question, body.get('message'), body.get('sql'), body.get('rows', [])[:3], ask.truth(sql)[:3], body.get('reading')))
    assert not wrong


@pytest.mark.parametrize('part', range(3))
def test_shop_figures_are_the_ones_worked_out_by_hand(shop, part):
    check(shop, SHOP[part::3])


VISITED = '(SELECT patient_id, visit_date, ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY visit_date, visit_id) n FROM visits)'
NEAR = 'SUM(EXISTS(SELECT 1 FROM visits v WHERE v.patient_id=p.patient_id AND JULIANDAY(visit_date)-JULIANDAY(registered_on) BETWEEN 0 AND 30))'


def test_clinic_figures_are_the_ones_worked_out_by_hand(clinic):
    # Most of these patients came before they were registered, which "within 30 days of registering" must not count.
    check(clinic, [
        ('Average days between visits', f'SELECT AVG(JULIANDAY(b.visit_date)-JULIANDAY(a.visit_date)) FROM {VISITED} a JOIN {VISITED} b ON a.patient_id=b.patient_id AND b.n=a.n+1'),
        ('Average days between first and second visit', f'SELECT AVG(JULIANDAY(b.visit_date)-JULIANDAY(a.visit_date)) FROM {VISITED} a JOIN {VISITED} b ON a.patient_id=b.patient_id AND b.n=2 WHERE a.n=1'),
        ('What percentage of patients had a visit within 30 days of registering?', f'SELECT 100.0*{NEAR}/COUNT(*), {NEAR}, COUNT(*) FROM patients p'),
        ('What percentage of patients had more than 3 visits?', 'SELECT 100.0*SUM((SELECT COUNT(*) FROM visits v WHERE v.patient_id=p.patient_id)>3)/COUNT(*), COUNT(*) FROM patients p'),
        ('Number of visits and number of patients', 'SELECT (SELECT COUNT(*) FROM visits), (SELECT COUNT(*) FROM patients)'),
    ])


@pytest.mark.parametrize('question,row', [
    ('average days between orders', (31,)), ('average days between first and second order', (31,)), ('average days from signup to last order', ((35 + 46 - 2) / 3,)),
    ('What percentage of customers placed an order within 30 days of signing up?', (50, 2, 4)), ('average total and number of customers', (9, 4)),
])
def test_a_file_without_definitions_works_by_its_column_names(plain, question, row):
    body = plain(question)
    assert right(body, [row]), (body.get('message'), body.get('sql'), body.get('rows'))
    assert not body['reading']['doubts']


def test_the_answer_says_who_is_missing(plain):
    assert '3 of 5 orders have no later one yet' in plain('average days between orders')['explanation']
    body = plain('What percentage of customers placed an order within 30 days of signing up?')
    assert '2 of 4 customers have no first order on or after it, and still count among all of them' in body['explanation']
    assert body['answer'].startswith('50% of all customers had an order within 30 days of the created date')


@pytest.mark.parametrize('question,said', [
    ('Average days between orders in 2026', 'the one that ends it'),
    ('Average days between refunds', 'cannot tell whose they are'),
    ('Average days from signup to fifth order', 'not to the fifth one'),
    ('What percentage of customers had revenue under 100?', 'would be missing from it'),
    ('What percentage of customers placed an order within 30 days of signing up by region?', 'one such share at a time'),
    ('What percentage of regions have revenue over 1000000?', 'a value, not a table'),
    ('Revenue in the East and average order value in the West', 'one at a time'),
    ('Number of orders and number of widgets', ''),
    ('Revenue in May 2026 and number of refunds in June 2026', ''),
    ('How many customers did not place an order within 30 days of signing up?', ''),
])
def test_what_it_cannot_work_out_is_asked_and_not_answered_in_part(shop, question, said):
    body = shop(question)
    assert body.get('status') == 'clarification_required' and said in body['message'], body


def test_the_question_it_offers_for_a_period_works(shop):
    offer = shop('Average days between orders in 2026')['suggestions'][0]
    body = shop(offer)
    assert right(body, shop.truth(f"SELECT AVG(g) FROM ({gaps(where=repr('2026') + '=SUBSTR(a.order_date,1,4)')})")) and 'by earlier order date' in body['scope'][0]


def test_a_follow_up_keeps_both_measures(shop):
    body = shop('by region', shop('Average order value and number of refunds')['conversation'])
    assert right(body, shop.truth("""SELECT region, (SELECT AVG(order_total) FROM orders JOIN customers x USING(customer_id) WHERE x.region=c.region AND status='completed'),
        (SELECT COUNT(*) FROM refunds JOIN orders USING(order_id) JOIN customers x USING(customer_id) WHERE x.region=c.region) FROM customers c GROUP BY 1"""))
