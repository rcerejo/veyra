"""How a question was read is shown with every answer, and checked against the query that ran."""
from datetime import date

import pytest

from app.query_engine.rereading import describe, doubts
from app.query_engine.service import QueryService
from test_second_domain import ANSWERS, clinic, data  # noqa: F401  (fixtures)

TODAY = date(2026, 7, 15)
ORDERS = "SELECT COUNT(*) FROM orders o JOIN customers c ON o.customer_id = c.customer_id"

# Questions Veyra once answered with a figure for something else, and the query it ran then.
MISREAD = [
    ('How many product categories do we have?', 'SELECT COUNT(*) FROM products'),
    ('How many customers logged in last month?', "SELECT COUNT(*) FROM customers"),
    ('Which region had the most cancelled orders in 2026?', "SELECT c.region, SUM(o.order_total) FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE o.status = 'cancelled' AND o.order_date >= '2026-01-01' AND o.order_date < '2027-01-01' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('Total value of cancelled orders in 2026', "SELECT COUNT(*) FROM orders WHERE status = 'cancelled' AND order_date >= '2026-01-01' AND order_date < '2027-01-01'"),
    ('Orders before March 2025', "SELECT * FROM orders WHERE order_date < '2025-04-01'"),
    ('Refunds after June 10, 2026', "SELECT * FROM refunds WHERE refund_date >= '2026-06-10'"),
    ('How many customers are neither in the East nor the West?', "SELECT COUNT(*) FROM customers WHERE region IN ('East', 'West')"),
    ('Paid search spend in June 2026', "SELECT SUM(spend_amount) FROM marketing_spend WHERE spend_date >= '2026-06-01' AND spend_date < '2026-07-01'"),
    ('How many customers bought both Software and Hardware?', "SELECT COUNT(*) FROM customers WHERE customer_id IN (SELECT o.customer_id FROM order_items i JOIN orders o ON i.order_id = o.order_id JOIN products p ON i.product_id = p.product_id WHERE p.category = 'Software' AND p.category = 'Hardware')"),
    ('How many orders were placed by customers who signed up in 2025?', "SELECT c.customer_name, COUNT(*) FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE c.signup_date >= '2025-01-01' AND c.signup_date < '2026-01-01' GROUP BY 1"),
    ('Total orders and total revenue in May 2026', "SELECT SUM(order_total) AS revenue FROM orders WHERE order_date >= '2026-05-01' AND order_date < '2026-06-01'"),
    ('Share of orders that were cancelled in 2026', "SELECT 100.0 * (SELECT COUNT(*) FROM orders WHERE status = 'cancelled' AND order_date >= '2026-01-01' AND order_date < '2027-01-01') / (SELECT COUNT(*) FROM orders)"),
]

READ_WELL = [
    ('How many cancelled orders were there in 2026?', "SELECT COUNT(*) FROM orders WHERE status = 'cancelled' AND order_date >= '2026-01-01' AND order_date < '2027-01-01'"),
    ('Which region had the most cancelled orders?', "SELECT c.region, COUNT(*) FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE o.status = 'cancelled' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('Total value of cancelled orders', "SELECT SUM(order_total) FROM orders WHERE status = 'cancelled'"),
    ('Orders before March 2025', "SELECT * FROM orders WHERE order_date < '2025-03-01'"),
    ('How many orders were placed by customers in the West?', ORDERS + " WHERE c.region = 'West'"),
    ('Orders by region', "SELECT c.region, COUNT(*) FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY 1"),
    ('How many orders were worth more than 1,000 dollars?', 'SELECT COUNT(*) FROM orders WHERE order_total > 1000'),
    ('How many customers never placed an order?', 'SELECT COUNT(*) FROM customers WHERE NOT customer_id IN (SELECT customer_id FROM orders)'),
]


@pytest.mark.parametrize('question,sql', MISREAD, ids=lambda v: v[:40])
def test_past_misreadings_are_noticed(question, sql):
    assert doubts(question, sql, today=TODAY, metrics=[['Revenue']] if 'revenue' in question else ())


@pytest.mark.parametrize('question,sql', READ_WELL, ids=lambda v: v[:40])
def test_a_right_reading_is_not_questioned(question, sql):
    assert doubts(question, sql, today=TODAY) == []


def test_what_a_follow_up_leaves_unsaid_is_not_a_doubt():
    sql = "SELECT SUM(order_total) AS revenue FROM orders WHERE order_date >= '2026-06-01' AND order_date < '2026-07-01'"
    assert doubts('and in June 2026?', sql, today=TODAY, continued=True, metrics=[['Revenue']]) == []
    assert doubts('and in May 2026?', sql, today=TODAY, continued=True, metrics=[['Revenue']])


def test_a_column_called_total_is_not_a_doubt():
    assert doubts('total by country', 'SELECT c.country, SUM(o.total) FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY 1', today=TODAY, metrics=[['Total']]) == []


@pytest.mark.parametrize('sql,text', [
    ("SELECT COUNT(*) FROM orders WHERE status = 'cancelled' AND order_date >= '2026-01-01' AND order_date < '2027-01-01'", 'The number of orders, only where status is cancelled and order date is from 2026-01-01 to 2026-12-31.'),
    ('SELECT COUNT(*) FROM customers WHERE NOT COALESCE(customer_id IN (SELECT customer_id FROM orders), 0)', 'The number of customers, only without orders.'),
    ("SELECT region, AVG(order_total) FROM orders GROUP BY 1 ORDER BY 2 DESC LIMIT 3", 'Average order total in orders for each region, the 3 with the highest.'),
    ('SELECT * FROM orders ORDER BY order_date DESC LIMIT 5', 'A list of orders, the 5 with the latest order date.'),
])
def test_a_query_without_a_plan_is_put_in_words(sql, text):
    assert describe(sql) == text


def test_every_answer_says_how_it_was_read(clinic):  # noqa: F811
    for question, text in [
        ('Billings in Kent last month', 'Billed amount, only where county is Kent, last month (2026-04-01 to 2026-04-30).'),
        ('Top 2 specialties by billings in Q1 2026', 'Billed amount for each specialty, the 2 with the highest, Q1 2026 (2026-01-01 to 2026-03-31).'),
        ('Visits by site', 'Visits for each site, all dates.'),
    ]:
        assert clinic(question)['reading'] == {'text': text, 'doubts': []}


def test_a_fault_in_the_reading_never_loses_the_answer(clinic, monkeypatch):  # noqa: F811
    monkeypatch.setattr(QueryService, '_reading', lambda *a: 1 / 0)
    answer = clinic('Visits by site')
    assert answer['rows'] and answer['reading'] is None


def test_ordinary_questions_are_answered_without_a_check(clinic):  # noqa: F811
    replies = [clinic(question) for question, sql in ANSWERS if sql]
    asked = [r['question'] for r in replies if r['reading']['doubts']]
    assert len(replies) > 15 and asked == []
