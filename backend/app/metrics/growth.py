from datetime import date

from app.database.sqlite import SQLiteAdapter
from app.metrics.activity import MetricSchemaError, require


def growth(adapter: SQLiteAdapter, start: date | None = None, end: date | None = None) -> dict:
    if start and end and start > end:
        raise MetricSchemaError('Choose a start date on or before the end date')
    schema = {t.name: {c.name for c in t.columns} for t in adapter.discover_schema()}
    require(schema, {'users': {'user_id','signup_date'}, 'orders': {'user_id','order_timestamp','revenue'}}, 'The overview')
    has_events = {'user_id','event_timestamp'} <= schema.get('events',set())
    has_channel = 'acquisition_channel' in schema['users']
    def run(sql):
        _, rows, truncated = adapter.execute_readonly(sql, 5000, 8)
        if truncated:
            raise MetricSchemaError('Growth result exceeds analysis limit')
        return rows
    # Without dates, cover the last four calendar months that actually hold data.
    last = run("SELECT MAX(day) AS day FROM (SELECT MAX(DATE(order_timestamp)) AS day FROM orders "
        + ("UNION ALL SELECT MAX(DATE(event_timestamp)) FROM events " if has_events else '') + "UNION ALL SELECT MAX(DATE(signup_date)) FROM users)")[0]['day']
    if end is None:
        if last is None:
            raise MetricSchemaError('Growth analytics needs at least one valid date in users, orders or events')
        end = date.fromisoformat(last)
    if start is None:
        months = end.year*12+end.month-1-3
        start = date(months//12, months%12+1, 1) if months >= 12 else date.min
    where = f"BETWEEN '{start}' AND '{end}'"
    returning = f"(SELECT COUNT(DISTINCT e.user_id) FROM events e JOIN users u ON u.user_id=e.user_id WHERE DATE(e.event_timestamp) {where} AND DATE(u.signup_date)<'{start}')" if has_events else 'NULL'
    summary = run(f"""SELECT
        (SELECT COUNT(*) FROM users WHERE DATE(signup_date) {where}) AS new_users,
        {returning} AS returning_users,
        (SELECT COALESCE(SUM(revenue),0) FROM orders WHERE DATE(order_timestamp) {where}) AS revenue,
        (SELECT COUNT(*) FROM users WHERE DATE(signup_date)<='{end}') AS registered_users""")[0]
    summary['revenue_per_registered_user'] = summary['revenue']/summary['registered_users'] if summary['registered_users'] else None
    channels = run(f"""SELECT u.acquisition_channel AS channel, COUNT(DISTINCT u.user_id) AS users,
        COALESCE(SUM(o.revenue),0) AS revenue FROM users u LEFT JOIN orders o ON o.user_id=u.user_id AND DATE(o.order_timestamp) {where}
        WHERE DATE(u.signup_date)<='{end}' GROUP BY u.acquisition_channel ORDER BY revenue DESC""") if has_channel else []
    monthly = run(f"SELECT strftime('%Y-%m',order_timestamp) AS month, SUM(revenue) AS revenue FROM orders WHERE DATE(order_timestamp) {where} GROUP BY month ORDER BY month")
    for i, row in enumerate(monthly):
        previous = monthly[i-1]['revenue'] if i else None
        row['growth_rate'] = row['revenue']/previous-1 if previous else None
    return {'data_through':last,'start':str(start),'end':str(end),'summary':summary,'channels':channels,'monthly_revenue':monthly,
            'definition':'Revenue from orders in the selected UTC dates; ARPU denominator is all registered users by period end. Returning users signed up before the period and had an event in the period. Monthly changes compare returned months; boundary months may be partial.'}
