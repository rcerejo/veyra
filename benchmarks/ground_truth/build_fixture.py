"""Create the commerce benchmark database. Same seed, same bytes of data, every time.

Independent of Veyra: only the standard library, and nothing from the product is imported.
"""
import argparse
from datetime import date, datetime, timedelta
import hashlib
from pathlib import Path
import random
import sqlite3

SEED = 41026
VERSION = 'commerce-v1'
AS_OF = date(2026, 7, 15)  # "Today" for every question. The data ends the day before.
START = date(2025, 1, 1)

SCHEMA = """
CREATE TABLE customers (
  customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL, segment TEXT NOT NULL, region TEXT NOT NULL,
  acquisition_channel TEXT, -- how the customer first found us; empty when unknown
  signup_date TEXT NOT NULL);
CREATE TABLE products (
  product_id INTEGER PRIMARY KEY, product_name TEXT NOT NULL, category TEXT NOT NULL, list_price REAL NOT NULL);
CREATE TABLE orders (
  order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
  order_date TEXT NOT NULL, status TEXT NOT NULL, order_total REAL NOT NULL);
CREATE TABLE order_items (
  order_item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(order_id),
  product_id INTEGER NOT NULL REFERENCES products(product_id), quantity INTEGER NOT NULL, line_total REAL NOT NULL);
CREATE TABLE refunds (
  refund_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(order_id),
  refund_date TEXT NOT NULL, refund_amount REAL NOT NULL, reason TEXT);
CREATE TABLE events (
  event_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
  event_type TEXT NOT NULL, event_at TEXT NOT NULL);
CREATE TABLE campaigns (
  campaign_id INTEGER PRIMARY KEY, campaign_name TEXT NOT NULL, channel TEXT NOT NULL);
CREATE TABLE marketing_spend (
  spend_id INTEGER PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES campaigns(campaign_id),
  spend_date TEXT NOT NULL, spend_amount REAL NOT NULL, clicks INTEGER NOT NULL);
"""
SEGMENTS = {'Enterprise': (.12, 5.0, .055), 'Mid-Market': (.2, 2.4, .045), 'Small Business': (.28, 1.2, .035), 'Consumer': (.4, .6, .025)}  # share, size, daily order rate
REGIONS = {'North': .3, 'South': .25, 'East': .25, 'West': .2}
CHANNELS = {'organic': .32, 'paid_search': .22, 'paid_social': .16, 'referral': .16, 'email': .11, None: .03}
PRODUCTS = {'Software': ['Atlas Planner', 'Beacon Reports', 'Cobalt Vault', 'Delta Sync', 'Ember Notes', 'Fjord Studio'],
    'Hardware': ['Granite Router', 'Harbor Dock', 'Indigo Sensor', 'Juniper Printer', 'Keystone Display', 'Lumen Camera'],
    'Services': ['Migration Package', 'Onboarding Session', 'Priority Care', 'Quarterly Checkup', 'Remote Training', 'Security Assessment'],
    'Accessories': ['Travel Case', 'Universal Adapter', 'Velvet Sleeve', 'Wall Mount', 'Xeno Cable', 'Yellow Stand']}
PRICES = {'Software': (90, 420), 'Hardware': (120, 900), 'Services': (150, 1100), 'Accessories': (12, 70)}
FIRST = 'Aster Birch Cedar Dahlia Elm Fern Ginkgo Hazel Iris Jasmine Kelp Laurel Maple Nettle Olive Poplar Quince Rowan Sage Thistle'.split()
LAST = 'Analytics Bakery Clinic Dynamics Farms Group Holdings Imports Journal Kitchens Labs Motors Networks Outfitters Partners Records Studios Traders Ventures Works'.split()


def pick(rng, weights):
    return rng.choices(list(weights), weights=[w if isinstance(w, float) else w[0] for w in weights.values()])[0]


def generate(path):
    rng = random.Random(SEED)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    products = []
    for category, names in PRODUCTS.items():
        for name in names:
            products.append((len(products) + 1, name, category, round(rng.uniform(*PRICES[category]), 2)))
    db.executemany('INSERT INTO products VALUES (?,?,?,?)', products)
    sold = [p for p in products if p[1] not in ('Yellow Stand', 'Quarterly Checkup')]  # Two products never sell.
    days = (AS_OF - START).days
    order = item = refund = event = 0
    for customer in range(1, 901):
        segment, region, channel = pick(rng, SEGMENTS), pick(rng, REGIONS), pick(rng, CHANNELS)
        joined = START + timedelta(days=int(days * rng.random() ** .85))
        name = f'{FIRST[(customer - 1) % 20]} {LAST[(customer - 1) // 20 % 20]}' + (f' {(customer - 1) // 400 + 1}' if customer > 400 else '')
        db.execute('INSERT INTO customers VALUES (?,?,?,?,?,?)', (customer, name, segment, region, channel, joined.isoformat()))
        _, size, rate = SEGMENTS[segment]
        buys = rng.random() < {'paid_social': .62, 'paid_search': .74}.get(channel, .84)
        loyal = rng.uniform(.3, 1.6)
        for offset in range((AS_OF - joined).days):
            day = joined + timedelta(days=offset)
            age = max(.25, 1 - offset / 700)
            if rng.random() < .075 * loyal * age:
                for _ in range(rng.randint(1, 4)):
                    event += 1
                    kind = rng.choices(['login', 'view_product', 'add_to_cart', 'support_ticket'], weights=[45, 35, 16, 4])[0]
                    stamp = datetime(day.year, day.month, day.day, rng.randrange(24), rng.randrange(60), rng.randrange(60))
                    db.execute('INSERT INTO events VALUES (?,?,?,?)', (event, customer, kind, stamp.isoformat()))
            # East shrinks and West grows through 2026, so growth questions have clear answers.
            drift = 1 + ({'East': -.055, 'West': .07}.get(region, .01)) * max(0, (day.year - 2026) * 12 + day.month)
            season = 1.35 if day.month in (11, 12) else .85 if day.month in (2, 7) else 1
            if not buys or rng.random() >= rate * loyal * age * drift * season * .8:
                continue
            order += 1
            status = rng.choices(['completed', 'pending', 'cancelled'], weights=[84, 5, 11])[0]
            lines = []
            for product in rng.sample(sold, rng.choices([1, 2, 3, 4], weights=[45, 30, 17, 8])[0]):
                quantity = max(1, round(rng.expovariate(1 / (1.4 * size))))
                lines.append((product[0], quantity, round(quantity * product[3] * rng.uniform(.8, 1), 2)))
            total = round(sum(line[2] for line in lines), 2)
            db.execute('INSERT INTO orders VALUES (?,?,?,?,?)', (order, customer, day.isoformat(), status, total))
            for line in lines:
                item += 1
                db.execute('INSERT INTO order_items VALUES (?,?,?,?,?)', (item, order, *line))
            if status == 'completed' and rng.random() < (.13 if region == 'South' else .08):
                when = day + timedelta(days=rng.randint(1, 45))
                if when < AS_OF:
                    refund += 1
                    amount = total if rng.random() < .55 else round(total * rng.uniform(.1, .8), 2)
                    reason = rng.choices(['damaged', 'late delivery', 'changed mind', 'wrong item', None], weights=[28, 22, 25, 17, 8])[0]
                    db.execute('INSERT INTO refunds VALUES (?,?,?,?,?)', (refund, order, when.isoformat(), amount, reason))
    campaigns = [(1, 'Search Always On', 'paid_search'), (2, 'Search Brand', 'paid_search'), (3, 'Social Spring', 'paid_social'), (4, 'Social Retarget', 'paid_social'), (5, 'Newsletter', 'email')]
    db.executemany('INSERT INTO campaigns VALUES (?,?,?)', campaigns)
    spend = 0
    for offset in range(0, days, 3):
        day = START + timedelta(days=offset)
        for number, name, channel in campaigns:
            if name == 'Social Spring' and day.month not in (3, 4, 5):
                continue
            spend += 1
            amount = round({'paid_search': 260, 'paid_social': 190, 'email': 35}[channel] * rng.uniform(.6, 1.4) * (1 + offset / 900), 2)
            db.execute('INSERT INTO marketing_spend VALUES (?,?,?,?,?)', (spend, number, day.isoformat(), amount, int(amount * rng.uniform(.4, 1.1))))
    db.commit()
    return db


def digest(db):
    """One hash over every stored row, so a changed dataset cannot pass unnoticed."""
    seen = hashlib.sha256()
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
        for row in db.execute(f'SELECT * FROM "{table}" ORDER BY 1'):
            seen.update(repr((table, row)).encode())
    return seen.hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    made = generate(parser.parse_args().output)
    for (table,) in made.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        print(table, made.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
    print(VERSION, digest(made))
