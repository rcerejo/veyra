"""Questions written after the benchmark, to find answers that looked right and were not.

Each batch was asked before anything was changed for it. The expected figure is hand-written SQL.
"""
import importlib.util
import json
from pathlib import Path

import pytest

from app.core.config import get_settings
from test_second_domain import data, clinic, right  # noqa: F401
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parents[2] / 'benchmarks/ground_truth'
DONE = "status='completed'"
ORDERS = 'orders o JOIN customers c USING(customer_id)'
LINES = 'order_items i JOIN orders o USING(order_id) JOIN products p USING(product_id) JOIN customers c USING(customer_id)'

# What each was answered with before, where it was answered wrongly.
ONCE_WRONG = [
    ('How many product categories do we have?', "SELECT COUNT(DISTINCT category) FROM products"),
    ('Average daily ad spend in June 2026', "SELECT SUM(spend_amount)/30.0 FROM marketing_spend WHERE spend_date LIKE '2026-06%'"),
    ('How many customers logged in last month?', "SELECT COUNT(DISTINCT customer_id) FROM events WHERE event_type='login' AND event_at LIKE '2026-06%'"),
    ('How many customers bought a Hardware product?', f"SELECT COUNT(DISTINCT customer_id) FROM {LINES} WHERE o.{DONE} AND category='Hardware'"),
    ('Paid search spend in June 2026', "SELECT SUM(spend_amount) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE channel='paid_search' AND spend_date LIKE '2026-06%'"),
    ('Total value of cancelled orders in 2026', "SELECT SUM(order_total) FROM orders WHERE status='cancelled' AND order_date LIKE '2026%'"),
    ('Total value of pending orders', "SELECT SUM(order_total) FROM orders WHERE status='pending'"),
    ('How many customers are neither in the East nor the West?', "SELECT COUNT(*) FROM customers WHERE region NOT IN ('East','West')"),
    ('How many orders before March 2025?', "SELECT COUNT(*) FROM orders WHERE order_date<'2025-03-01'"),
    ('How many refunds after June 10, 2026', "SELECT COUNT(*) FROM refunds WHERE refund_date>='2026-06-11'"),
    # Found while building the reading preview.
    ('Which region had the most cancelled orders in 2026?', f"SELECT region,COUNT(*) FROM {ORDERS} WHERE status='cancelled' AND order_date LIKE '2026%' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('How many customers bought both Software and Hardware?', f"SELECT COUNT(*) FROM (SELECT 1 FROM {LINES} WHERE o.{DONE} AND category IN ('Software','Hardware') GROUP BY customer_id HAVING COUNT(DISTINCT category)=2)"),
    ('Share of orders that were cancelled in 2026', "SELECT 100.0*SUM(status='cancelled')/COUNT(*) FROM orders WHERE order_date LIKE '2026%'"),
    ('How many orders were placed by customers who signed up in 2025?', f"SELECT COUNT(*) FROM {ORDERS} WHERE signup_date LIKE '2025%'"),
    ('How many orders were placed by customers in the West?', f"SELECT COUNT(*) FROM {ORDERS} WHERE region='West'"),
    ('Revenue per order in June 2026', f"SELECT AVG(order_total) FROM orders WHERE {DONE} AND order_date LIKE '2026-06%'"),
    ('Average revenue per order in June 2026', f"SELECT AVG(order_total) FROM orders WHERE {DONE} AND order_date LIKE '2026-06%'"),
    ('Revenue per order by region in 2026', f"SELECT region,AVG(order_total) FROM {ORDERS} WHERE {DONE} AND order_date LIKE '2026%' GROUP BY 1"),
    ('Refund amount per refund', "SELECT AVG(refund_amount) FROM refunds"),
]
ANSWERS = [
    ('What is the highest order total?', "SELECT MAX(order_total) FROM orders"),
    ('What was the largest refund we ever paid?', "SELECT MAX(refund_amount) FROM refunds"),
    ('What is the smallest completed order?', f"SELECT MIN(order_total) FROM orders WHERE {DONE}"),
    ('How many products are in the Software category?', "SELECT COUNT(*) FROM products WHERE category='Software'"),
    ('What is the average list price of a product?', "SELECT AVG(list_price) FROM products"),
    ('What is the most expensive product?', "SELECT product_name,list_price FROM products ORDER BY list_price DESC LIMIT 1"),
    ('What is the cheapest product in Hardware?', "SELECT product_name,list_price FROM products WHERE category='Hardware' ORDER BY list_price LIMIT 1"),
    ('How many regions do we sell in?', "SELECT COUNT(DISTINCT region) FROM customers"),
    ('How many orders are pending?', "SELECT COUNT(*) FROM orders WHERE status='pending'"),
    ('How many cancelled orders were there in 2025?', "SELECT COUNT(*) FROM orders WHERE status='cancelled' AND order_date LIKE '2025%'"),
    ('Count of refunds by reason', "SELECT reason,COUNT(*) FROM refunds GROUP BY 1"),
    ('How many clicks did our campaigns get in 2026?', "SELECT SUM(clicks) FROM marketing_spend WHERE spend_date LIKE '2026%'"),
    ('Total clicks by campaign', "SELECT campaign_name,SUM(clicks) FROM marketing_spend JOIN campaigns USING(campaign_id) GROUP BY campaign_id"),
    ('What is the average refund amount?', "SELECT AVG(refund_amount) FROM refunds"),
    ('How many orders does each status have?', "SELECT status,COUNT(*) FROM orders GROUP BY 1"),
    ('How many enterprise customers are in the West?', "SELECT COUNT(*) FROM customers WHERE segment='Enterprise' AND region='West'"),
    ('What is the median order total?', "SELECT AVG(order_total) FROM (SELECT order_total,ROW_NUMBER() OVER (ORDER BY order_total) r,COUNT(*) OVER () n FROM orders) WHERE r IN ((n+1)/2,(n+2)/2)"),
    ('How many support tickets were opened in May 2026?', "SELECT COUNT(*) FROM events WHERE event_type='support_ticket' AND event_at LIKE '2026-05%'"),
    ('Which product sold the most units?', f"SELECT product_name,SUM(quantity) FROM {LINES} WHERE o.{DONE} GROUP BY product_id ORDER BY 2 DESC LIMIT 1"),
    ('Which category brought in the most revenue in 2025?', f"SELECT category,SUM(line_total) FROM {LINES} WHERE o.{DONE} AND order_date LIKE '2025%' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('Units sold by category in Q1 2026', f"SELECT category,SUM(quantity) FROM {LINES} WHERE o.{DONE} AND order_date>='2026-01-01' AND order_date<'2026-04-01' GROUP BY 1"),
    ('How many orders contained Atlas Planner?', f"SELECT COUNT(DISTINCT o.order_id) FROM {LINES} WHERE product_name='Atlas Planner'"),
    ('Revenue from enterprise customers by category in 2026', f"SELECT category,SUM(line_total) FROM {LINES} WHERE o.{DONE} AND segment='Enterprise' AND order_date LIKE '2026%' GROUP BY 1"),
    ('Refunded amount by region', "SELECT region,SUM(refund_amount) FROM refunds JOIN orders USING(order_id) JOIN customers USING(customer_id) GROUP BY 1"),
    ('How many customers have had a refund?', "SELECT COUNT(DISTINCT customer_id) FROM refunds JOIN orders USING(order_id)"),
    ('Which campaign had the lowest spend in 2025?', "SELECT campaign_name,SUM(spend_amount) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE spend_date LIKE '2025%' GROUP BY campaign_id ORDER BY 2 LIMIT 1"),
    ('How many orders did customers from the East place in March 2026?', f"SELECT COUNT(*) FROM {ORDERS} WHERE region='East' AND order_date LIKE '2026-03%'"),
    ('Customers by acquisition channel', "SELECT acquisition_channel,COUNT(*) FROM customers GROUP BY 1"),
    ('How many products have never been sold?', f"SELECT COUNT(*) FROM products WHERE product_id NOT IN (SELECT product_id FROM order_items JOIN orders USING(order_id) WHERE {DONE})"),
    ('Ad spend by channel in Q2 2026', "SELECT channel,SUM(spend_amount) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE spend_date>='2026-04-01' AND spend_date<'2026-07-01' GROUP BY 1"),
    ('Total list price of all products', "SELECT SUM(list_price) FROM products"),
    ('How many orders were placed yesterday?', "SELECT COUNT(*) FROM orders WHERE order_date='2026-07-14'"),
    ('How many customers signed up in the second half of 2025?', "SELECT COUNT(*) FROM customers WHERE signup_date>='2025-07-01' AND signup_date<'2026-01-01'"),
    ('Revenue on June 15 2026', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date='2026-06-15'"),
    ('Revenue between May 10 and May 20, 2026', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date BETWEEN '2026-05-10' AND '2026-05-20'"),
    ('When was our first order?', "SELECT MIN(order_date) FROM orders"),
    ('What is the date of the latest refund?', "SELECT MAX(refund_date) FROM refunds"),
    ('Refunds issued in the last two weeks', "SELECT SUM(refund_amount) FROM refunds WHERE refund_date>='2026-07-01' AND refund_date<'2026-07-15'"),
    ('Signups by month since October 2025', "SELECT substr(signup_date,1,7),COUNT(*) FROM customers WHERE signup_date>='2025-10-01' AND signup_date<'2026-07-16' GROUP BY 1"),
    ('Which day had the most orders in 2026?', "SELECT order_date,COUNT(*) FROM orders WHERE order_date LIKE '2026%' GROUP BY 1 ORDER BY 2 DESC,1 LIMIT 1"),
    ('Net revenue in the first quarter of 2026', f"SELECT (SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date>='2026-01-01' AND order_date<'2026-04-01')-(SELECT SUM(refund_amount) FROM refunds WHERE refund_date>='2026-01-01' AND refund_date<'2026-04-01')"),
    ('How many events did we record in 2025 by type?', "SELECT event_type,COUNT(*) FROM events WHERE event_at LIKE '2025%' GROUP BY 1"),
    ('Ad spend this year to date', "SELECT SUM(spend_amount) FROM marketing_spend WHERE spend_date>='2026-01-01' AND spend_date<'2026-07-16'"),
    ('Revenue for the week starting June 1 2026', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date>='2026-06-01' AND order_date<'2026-06-08'"),
    ('Largest order placed in 2026', "SELECT MAX(order_total) FROM orders WHERE order_date LIKE '2026%'"),
    ('Average order total for cancelled orders', "SELECT AVG(order_total) FROM orders WHERE status='cancelled'"),
    ('How many customers have logged in this year?', "SELECT COUNT(DISTINCT customer_id) FROM events WHERE event_type='login' AND event_at LIKE '2026%'"),
    ('Biggest order last quarter', "SELECT MAX(order_total) FROM orders WHERE order_date>='2026-04-01' AND order_date<'2026-07-01'"),
    ('How many distinct refund reasons are there?', "SELECT COUNT(DISTINCT reason) FROM refunds"),
    ('Average list price by category', "SELECT category,AVG(list_price) FROM products GROUP BY 1"),
    ('Average ad spend per day in Q2 2026', "SELECT SUM(spend_amount)/91.0 FROM marketing_spend WHERE spend_date>='2026-04-01' AND spend_date<'2026-07-01'"),
    ('Average number of orders per day in May 2026', "SELECT COUNT(*)/31.0 FROM orders WHERE order_date LIKE '2026-05%'"),
    ('How many customers bought Software in 2025?', f"SELECT COUNT(DISTINCT customer_id) FROM {LINES} WHERE o.{DONE} AND category='Software' AND order_date LIKE '2025%'"),
    ('How many customers have never bought anything?', f"SELECT COUNT(*) FROM customers WHERE customer_id NOT IN (SELECT customer_id FROM orders WHERE {DONE})"),
    ('How many orders included a Services product?', f"SELECT COUNT(DISTINCT o.order_id) FROM {LINES} WHERE category='Services'"),
    ('What percentage of refunds were for damaged items?', "SELECT 100.0*SUM(COALESCE(reason,'')='damaged')/COUNT(*) FROM refunds"),
    ('How many clicks did Search Brand get last month?', "SELECT SUM(clicks) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE campaign_name='Search Brand' AND spend_date LIKE '2026-06%'"),
    ('Which region has the most customers?', "SELECT region,COUNT(*) FROM customers GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('Which segment has the fewest customers?', "SELECT segment,COUNT(*) FROM customers GROUP BY 1 ORDER BY 2 LIMIT 1"),
    ('Top 3 products by units sold in the South', f"SELECT product_name,SUM(quantity) FROM {LINES} WHERE o.{DONE} AND region='South' GROUP BY product_id ORDER BY 2 DESC LIMIT 3"),
    ('Number of orders by segment and region', f"SELECT segment,region,COUNT(*) FROM {ORDERS} GROUP BY 1,2"),
    ('Average order value by segment last quarter', f"SELECT segment,AVG(order_total) FROM {ORDERS} WHERE {DONE} AND order_date>='2026-04-01' AND order_date<'2026-07-01' GROUP BY 1"),
    ('What was the date of our first order?', "SELECT MIN(order_date) FROM orders"),
    ('Cancelled orders by month in 2026', "SELECT substr(order_date,1,7),COUNT(*) FROM orders WHERE status='cancelled' AND order_date LIKE '2026%' GROUP BY 1"),
    ('Revenue last week', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date>='2026-07-06' AND order_date<'2026-07-13'"),
    ('Revenue for the first half of 2026', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date>='2026-01-01' AND order_date<'2026-07-01'"),
    ('Events by month and type in 2026', "SELECT substr(event_at,1,7),event_type,COUNT(*) FROM events WHERE event_at LIKE '2026%' GROUP BY 1,2"),
    ('How many customers viewed a product last month?', "SELECT COUNT(DISTINCT customer_id) FROM events WHERE event_type='view_product' AND event_at LIKE '2026-06%'"),
    ('How many customers raised a support ticket in 2026?', "SELECT COUNT(DISTINCT customer_id) FROM events WHERE event_type='support_ticket' AND event_at LIKE '2026%'"),
    ('How many products cost more than 200?', "SELECT COUNT(*) FROM products WHERE list_price>200"),
    ('How many orders were worth more than 1000 in 2026?', "SELECT COUNT(*) FROM orders WHERE order_total>1000 AND order_date LIKE '2026%'"),
    ('How many completed orders were over 500 last month?', f"SELECT COUNT(*) FROM orders WHERE {DONE} AND order_total>500 AND order_date LIKE '2026-06%'"),
    ('Revenue from orders over 1000', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_total>1000"),
    ('Customers in the North who signed up in 2026', "SELECT COUNT(*) FROM customers WHERE region='North' AND signup_date LIKE '2026%'"),
    ('How many customers came from organic?', "SELECT COUNT(*) FROM customers WHERE acquisition_channel='organic'"),
    ('How many customers have an unknown acquisition channel?', "SELECT COUNT(*) FROM customers WHERE acquisition_channel IS NULL"),
    ('What are our best selling categories by units?', f"SELECT category,SUM(quantity) FROM {LINES} WHERE o.{DONE} GROUP BY 1"),
    ('Which customer has spent the most?', f"SELECT customer_name,SUM(order_total) FROM {ORDERS} WHERE {DONE} GROUP BY c.customer_id ORDER BY 2 DESC LIMIT 1"),
    ('Which campaign got the most clicks this year?', "SELECT campaign_name,SUM(clicks) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE spend_date LIKE '2026%' GROUP BY campaign_id ORDER BY 2 DESC LIMIT 1"),
    ('How many campaigns are there per channel?', "SELECT channel,COUNT(*) FROM campaigns GROUP BY 1"),
    ('Median refund amount in 2025', "SELECT AVG(refund_amount) FROM (SELECT refund_amount,ROW_NUMBER() OVER (ORDER BY refund_amount) r,COUNT(*) OVER () n FROM refunds WHERE refund_date LIKE '2025%') WHERE r IN ((n+1)/2,(n+2)/2)"),
    ('Lowest list price in Accessories', "SELECT MIN(list_price) FROM products WHERE category='Accessories'"),
    ('Units sold per product in June 2026', f"SELECT product_name,SUM(quantity) FROM {LINES} WHERE o.{DONE} AND order_date LIKE '2026-06%' GROUP BY product_id"),
    ('Orders by day last week', "SELECT order_date,COUNT(*) FROM orders WHERE order_date>='2026-07-06' AND order_date<'2026-07-13' GROUP BY 1"),
    ('How many refunds over 500 did we issue in 2026?', "SELECT COUNT(*) FROM refunds WHERE refund_amount>500 AND refund_date LIKE '2026%'"),
    ('What was our smallest refund in 2026?', "SELECT MIN(refund_amount) FROM refunds WHERE refund_date LIKE '2026%'"),
    ('How many customers signed up before 2025?', "SELECT COUNT(*) FROM customers WHERE signup_date<'2025-01-01'"),
    ('Number of customers who signed up after May 2026', "SELECT COUNT(*) FROM customers WHERE signup_date>='2026-06-01'"),
    ('How many orders were placed on July 4 2026?', "SELECT COUNT(*) FROM orders WHERE order_date='2026-07-04'"),
    ('Refunded amount in the past 7 days', "SELECT SUM(refund_amount) FROM refunds WHERE refund_date>='2026-07-08' AND refund_date<'2026-07-15'"),
    ('Revenue in Q4 of last year', f"SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date>='2025-10-01' AND order_date<'2026-01-01'"),
    ('How many orders did we get this month so far?', "SELECT COUNT(*) FROM orders WHERE order_date>='2026-07-01' AND order_date<'2026-07-16'"),
    ('How many signups did we have between January and March 2026?', "SELECT COUNT(*) FROM customers WHERE signup_date>='2026-01-01' AND signup_date<'2026-04-01'"),
    ('Which month had the highest number of refunds in 2025?', "SELECT substr(refund_date,1,7),COUNT(*) FROM refunds WHERE refund_date LIKE '2025%' GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('How much did customers in the West spend in 2026?', f"SELECT SUM(order_total) FROM {ORDERS} WHERE {DONE} AND region='West' AND order_date LIKE '2026%'"),
    ('How much did Consumer customers spend on Hardware?', f"SELECT SUM(line_total) FROM {LINES} WHERE o.{DONE} AND segment='Consumer' AND category='Hardware'"),
    ('Email marketing spend in 2026', "SELECT SUM(spend_amount) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE channel='email' AND spend_date LIKE '2026%'"),
    ('How much did we spend on Search Brand in Q1 2026?', "SELECT SUM(spend_amount) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE campaign_name='Search Brand' AND spend_date>='2026-01-01' AND spend_date<'2026-04-01'"),
    ('What was the revenue from Atlas Planner in 2026?', f"SELECT SUM(line_total) FROM {LINES} WHERE o.{DONE} AND product_name='Atlas Planner' AND order_date LIKE '2026%'"),
    ('Average line total by category', "SELECT category,AVG(line_total) FROM order_items JOIN products USING(product_id) GROUP BY 1"),
    ('How many units of Hardware did we sell in the North in 2026?', f"SELECT SUM(quantity) FROM {LINES} WHERE o.{DONE} AND category='Hardware' AND region='North' AND order_date LIKE '2026%'"),
    ('How many customers in the East bought Accessories?', f"SELECT COUNT(DISTINCT customer_id) FROM {LINES} WHERE o.{DONE} AND category='Accessories' AND region='East'"),
    ('How many refunds were there per region in 2026?', "SELECT region,COUNT(*) FROM refunds JOIN orders USING(order_id) JOIN customers USING(customer_id) WHERE refund_date LIKE '2026%' GROUP BY 1"),
    ('Average refund amount by reason', "SELECT reason,AVG(refund_amount) FROM refunds GROUP BY 1"),
    ('Which segment generates the highest average order value?', f"SELECT segment,AVG(order_total) FROM {ORDERS} WHERE {DONE} GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    ('Revenue by customer for the West region in June 2026', f"SELECT customer_name,SUM(order_total) FROM {ORDERS} WHERE {DONE} AND region='West' AND order_date LIKE '2026-06%' GROUP BY c.customer_id"),
    ('How many orders have no refund?', "SELECT COUNT(*) FROM orders WHERE order_id NOT IN (SELECT order_id FROM refunds)"),
    ('What is the average price of products in Services?', "SELECT AVG(list_price) FROM products WHERE category='Services'"),
    ('How many cancelled orders came from enterprise customers?', f"SELECT COUNT(*) FROM {ORDERS} WHERE status='cancelled' AND segment='Enterprise'"),
    ('What is the breakdown of orders by status in June 2026?', "SELECT status,COUNT(*) FROM orders WHERE order_date LIKE '2026-06%' GROUP BY 1"),
    ('Lowest revenue month in 2025', f"SELECT substr(order_date,1,7),SUM(order_total) FROM orders WHERE {DONE} AND order_date LIKE '2025%' GROUP BY 1 ORDER BY 2 LIMIT 1"),
    ('How many logins were there in June 2026?', "SELECT COUNT(*) FROM events WHERE event_type='login' AND event_at LIKE '2026-06%'"),
    ('How many customers added something to their cart in May 2026?', "SELECT COUNT(DISTINCT customer_id) FROM events WHERE event_type='add_to_cart' AND event_at LIKE '2026-05%'"),
    ('What is our largest customer by revenue?', f"SELECT customer_name,SUM(order_total) FROM {ORDERS} WHERE {DONE} GROUP BY c.customer_id ORDER BY 2 DESC LIMIT 1"),
    ('How many new customers did we add each month in 2026?', "SELECT substr(signup_date,1,7),COUNT(*) FROM customers WHERE signup_date LIKE '2026%' GROUP BY 1"),
    ('What was the total ad spend on paid social during 2025?', "SELECT SUM(spend_amount) FROM marketing_spend JOIN campaigns USING(campaign_id) WHERE channel='paid_social' AND spend_date LIKE '2025%'"),
    ('How many mid-market customers are in the South?', "SELECT COUNT(*) FROM customers WHERE segment='Mid-Market' AND region='South'"),
    ('Sum of refund amounts for orders placed in 2025', "SELECT SUM(refund_amount) FROM refunds JOIN orders USING(order_id) WHERE order_date LIKE '2025%'"),
    ('Count customers by region and segment', "SELECT region,segment,COUNT(*) FROM customers GROUP BY 1,2"),
    ('Revenue for Software or Hardware in 2026', f"SELECT SUM(line_total) FROM {LINES} WHERE o.{DONE} AND category IN ('Software','Hardware') AND order_date LIKE '2026%'"),
    ('Least popular product by units in 2026', f"SELECT product_name,SUM(quantity) FROM {LINES} WHERE o.{DONE} AND order_date LIKE '2026%' GROUP BY product_id ORDER BY 2 LIMIT 1"),
]
# Asking is right here: the words fit two different figures.
ASKED = ['Average number of items per order', 'units per order in 2026', 'Total refunds for enterprise customers in 2026', 'How many items were sold in total in June 2026?', 'Total amount of orders in 2026']


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    spec = importlib.util.spec_from_file_location('commerce_fixture', ROOT / 'build_fixture.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path_factory.mktemp('commerce') / 'commerce.db'
    module.generate(path).close()
    return path, module.AS_OF


@pytest.fixture
def shop(client, database, built, monkeypatch):
    path = database.parent / 'commerce.db'
    path.write_bytes(built[0].read_bytes())
    monkeypatch.setattr(get_settings(), 'today', built[1])
    assert client.post('/api/databases/activate', json={'name': 'commerce.db'}).status_code == 200
    current, contracts = client.get('/api/context').json(), json.loads((ROOT / 'contracts.json').read_text())
    saved = client.post('/api/context', json={k: current[k] for k in ('database', 'fingerprint', 'version')} | {'terms': []} | {k: contracts[k] for k in ('metrics', 'dimensions', 'segments')})
    assert saved.status_code == 200, saved.text

    def ask(question, conversation=None):
        return client.post('/api/query', json={'question': question, 'conversation': conversation}).json()

    def truth(sql):
        with closing(sqlite3.connect(path)) as db:
            return db.execute(sql).fetchall()
    ask.truth = truth
    return ask


@pytest.mark.parametrize('question,sql', ONCE_WRONG)
def test_an_answer_that_was_wrong_is_right(shop, question, sql):
    body = shop(question)
    assert right(body, shop.truth(sql)), (body.get('message'), body.get('sql'), body.get('rows', [])[:3])


def test_everyday_wordings_give_the_figure_worked_out_by_hand(shop):
    wrong = []
    for question, sql in ANSWERS:
        body = shop(question)
        if not right(body, shop.truth(sql)):
            wrong.append((question, body.get('message'), body.get('sql'), body.get('rows', [])[:2]))
    assert not wrong


@pytest.mark.parametrize('question', ASKED)
def test_words_with_two_readings_are_asked_about(shop, question):
    assert shop(question).get('status') == 'clarification_required'


@pytest.mark.parametrize('question,sql', [
    ('How many patients are neither with Bupa nor Aviva?', "SELECT COUNT(*) FROM patients WHERE insurer IS NULL OR insurer NOT IN ('Bupa','Aviva')"),
    ('Value of voided bills in 2025', "SELECT SUM(bill_amount) FROM bills WHERE bill_status='voided' AND billed_on LIKE '2025%'"),
    ('How many specialties do we offer?', 'SELECT COUNT(DISTINCT specialty) FROM doctors'),
    ('Visits after April 2026', "SELECT COUNT(*) FROM visits WHERE visit_date>='2026-05-01'"),
    ('How many visits lasted longer than 30 minutes?', 'SELECT COUNT(*) FROM visits WHERE minutes>30'),
])
def test_the_same_rules_hold_for_another_business(clinic, question, sql):
    body = clinic(question)
    assert right(body, clinic.truth(sql)), (body.get('message'), body.get('sql'))


def between(a, b):
    return f"(SELECT SUM(order_total) FROM orders WHERE {DONE} AND order_date>='{a}' AND order_date<'{b}')"


@pytest.mark.parametrize('question,now,before', [
    ('Is revenue up this month?', ('2026-07-01', '2026-08-01'), ('2026-06-01', '2026-07-01')),
    ('Revenue this quarter vs last quarter', ('2026-07-01', '2026-10-01'), ('2026-04-01', '2026-07-01')),
    ('Revenue month to date vs last month', ('2026-07-01', '2026-07-16'), ('2026-06-01', '2026-06-16')),
    ('Revenue month to date compared with the same period last month', ('2026-07-01', '2026-07-16'), ('2026-06-01', '2026-06-16')),
    ('Revenue year to date vs last year', ('2026-01-01', '2026-07-16'), ('2025-01-01', '2025-07-16')),
])
def test_a_period_that_has_only_begun_is_not_compared_in_silence(shop, question, now, before):
    body = shop(question)
    assert right(body, shop.truth(f'SELECT {between(*now)},{between(*before)}')), (body.get('message'), body.get('rows'))
    assert ('is not over' in body['answer']) == ('to date' not in question)


@pytest.mark.parametrize('question', ['Compare revenue in May 2026 with April 2026', 'Revenue last month vs the month before'])
def test_two_finished_periods_need_no_warning(shop, question):
    assert 'is not over' not in shop(question)['answer']


def test_a_list_of_orders_is_still_there_when_asked_for(shop):
    for question in ('Revenue by order in June 2026', 'Revenue for each order in June 2026'):
        assert right(shop(question), shop.truth(f"SELECT order_id,order_total FROM orders WHERE {DONE} AND order_date LIKE '2026-06%'"))


def test_a_follow_up_can_ask_for_it_per_order(shop):
    first = shop('Revenue in June 2026')
    then = shop('make that per order', first['conversation'])
    assert right(then, shop.truth(f"SELECT AVG(order_total) FROM orders WHERE {DONE} AND order_date LIKE '2026-06%'"))
    assert then['reading']['doubts'] == []
