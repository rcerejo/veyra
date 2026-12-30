"""Small building blocks for hand-written reference SQL. Nothing here is shared with Veyra."""
Q2, Q1 = ('2026-04-01', '2026-07-01'), ('2026-01-01', '2026-04-01')
Y25, Y26 = ('2025-01-01', '2026-01-01'), ('2026-01-01', '2027-01-01')
MAR26, MAY26, JUN26, JUL26 = [(f'2026-0{m}-01', f'2026-0{m + 1}-01') for m in (3, 5, 6, 7)]
D30 = ('2026-06-15', '2026-07-15')
PAID = "('paid_search','paid_social')"


def on(column, window):
    """Start included, end not included."""
    start, end = window
    return ' AND '.join([f"{column}>='{start}'"] * bool(start) + [f"{column}<'{end}'"] * bool(end)) or '1=1'


def bucket(by, column):
    return {'month': f"STRFTIME('%Y-%m',{column})", 'quarter': f"STRFTIME('%Y',{column})||'-Q'||((STRFTIME('%m',{column})+2)/3)"}.get(by)


def _sum(source, value, column, window, by, where):
    group = bucket(by, column)
    head = f'{group} AS m, ' if group else f'{by if "." in by else "c." + by} AS {by.split(".")[-1]}, ' if by else ''
    return f"SELECT {head}{value} AS v FROM {source} WHERE {on(column, window or (None, None))}{' AND ' + where if where else ''}" + (' GROUP BY 1' if by else '')


def rev(window=None, by=None, where=None):
    return _sum('orders o JOIN customers c ON c.customer_id=o.customer_id', 'SUM(o.order_total)', 'o.order_date', window, by, "o.status='completed'" + (f' AND {where}' if where else ''))


def ref(window=None, by=None, where=None):
    return _sum('refunds r JOIN orders o ON o.order_id=r.order_id JOIN customers c ON c.customer_id=o.customer_id', 'SUM(r.refund_amount)', 'r.refund_date', window, by, where)


def net(window=None, by=None, where=None):
    if not by:
        return f'SELECT COALESCE(({rev(window, by, where)}),0)-COALESCE(({ref(window, by, where)}),0) AS v'
    name = 'm' if bucket(by, 'x') else by
    return f'SELECT a.{name}, a.v-COALESCE(b.v,0) AS v FROM ({rev(window, by, where)}) a LEFT JOIN ({ref(window, by, where)}) b ON a.{name} IS b.{name}'


def items(window=None, by=None, where=None, what='SUM(i.line_total)'):
    return _sum('order_items i JOIN orders o ON o.order_id=i.order_id JOIN products p ON p.product_id=i.product_id JOIN customers c ON c.customer_id=o.customer_id', what, 'o.order_date', window, by, "o.status='completed'" + (f' AND {where}' if where else ''))


def done(window=None, where=None):
    return f"SELECT COUNT(*) FROM orders o JOIN customers c ON c.customer_id=o.customer_id WHERE o.status='completed' AND {on('o.order_date', window or (None, None))}" + (f' AND {where}' if where else '')


def buyers(window=None, where=None):
    return done(window, where).replace('COUNT(*)', 'COUNT(DISTINCT o.customer_id)')


def active(window=None, where=None):
    return f"SELECT COUNT(DISTINCT e.customer_id) FROM events e JOIN customers c ON c.customer_id=e.customer_id WHERE {on('e.event_at', window or (None, None))}" + (f' AND {where}' if where else '')


def signups(window=None, where=None):
    return f"SELECT COUNT(*) FROM customers c WHERE {on('c.signup_date', window or (None, None))}" + (f' AND {where}' if where else '')


def spend(window=None, paid=False):
    return f"SELECT SUM(m.spend_amount) FROM marketing_spend m JOIN campaigns k ON k.campaign_id=m.campaign_id WHERE {on('m.spend_date', window or (None, None))}" + (f' AND k.channel IN {PAID}' if paid else '')


REPEAT = "SELECT 100.0*SUM(n>=2)/COUNT(*) FROM (SELECT customer_id, COUNT(*) n FROM orders WHERE status='completed' GROUP BY 1)"
LATEST = '2026-06-15'  # 30 days before today: later starts have not had their 30 days.


def retained(window=None, by=None, where=None):
    group = bucket(by, 'c.signup_date') or (by and 'c.' + by)
    return (f"SELECT {group + ' AS ' + ('m' if by in ('month', 'quarter') else by) + ', ' if by else ''}100.0*SUM(EXISTS(SELECT 1 FROM events e WHERE e.customer_id=c.customer_id AND JULIANDAY(DATE(e.event_at))-JULIANDAY(c.signup_date) BETWEEN 1 AND 30))/COUNT(*) AS v "
            f"FROM customers c WHERE c.signup_date<='{LATEST}' AND {on('c.signup_date', window or (None, None))}" + (f' AND {where}' if where else '') + (' GROUP BY 1' if by else ''))


def returned(window=None, by=None, where=None):
    return (f"WITH f AS (SELECT customer_id, MIN(order_date) d FROM orders WHERE status='completed' GROUP BY 1) SELECT {'c.' + by + ', ' if by else ''}100.0*SUM(EXISTS(SELECT 1 FROM orders o WHERE o.status='completed' AND o.customer_id=f.customer_id AND JULIANDAY(o.order_date)-JULIANDAY(f.d) BETWEEN 1 AND 30))/COUNT(*) AS v "
            f"FROM f JOIN customers c ON c.customer_id=f.customer_id WHERE f.d<='{LATEST}' AND {on('f.d', window or (None, None))}" + (f' AND {where}' if where else '') + (' GROUP BY 1' if by else ''))


def pair(metric, now, before, **options):
    """The two values of a comparison, in one row: this period, then the one it is compared with."""
    return f'SELECT ({metric(now, **options)}) AS now, ({metric(before, **options)}) AS before'


def change(metric, now, before, **options):
    return f'SELECT 100.0*(now-before)/before FROM ({pair(metric, now, before, **options)})'


def both(metric, now, before, by, where=None):
    """Now and before for every group."""
    return f'SELECT a.{by}, a.v AS now, b.v AS before FROM ({metric(now, by=by, where=where)}) a JOIN ({metric(before, by=by, where=where)}) b ON a.{by} IS b.{by}'


def growth(series):
    """Percent change from the row before, for each period but the first."""
    return f'SELECT m, p FROM (SELECT m, 100.0*(v-LAG(v) OVER (ORDER BY m))/LAG(v) OVER (ORDER BY m) AS p FROM ({series})) WHERE p IS NOT NULL'


class Q(dict):
    def __init__(self, question, sql=None, behavior=None, **fields):
        super().__init__(question=question, sql=sql, behavior=behavior or ('answer' if sql else 'clarify'), **fields)
