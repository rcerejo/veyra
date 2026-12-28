from collections import defaultdict
from datetime import date, timedelta

from app.database.sqlite import SQLiteAdapter
from app.metrics.activity import MetricSchemaError, require


def retention(adapter: SQLiteAdapter, activation_event: str = 'purchase') -> dict:
    schema = {t.name: {c.name for c in t.columns} for t in adapter.discover_schema()}
    require(schema, {"users": {"user_id", "signup_date"}, "events": {"user_id", "event_timestamp"}}, "Retention")

    def run(sql):
        _, rows, truncated = adapter.execute_readonly(sql, 100000, 8)
        if truncated:
            raise MetricSchemaError("Retention input exceeds the current 100,000-row analysis limit")
        return rows

    through = run("SELECT MAX(DATE(event_timestamp)) AS day FROM events")[0]["day"]
    if not through:
        raise MetricSchemaError("Retention requires timestamped events")
    cutoff = date.fromisoformat(through)
    rows = run("SELECT DATE(signup_date) AS cohort, COUNT(DISTINCT user_id) AS users FROM users WHERE DATE(signup_date) IS NOT NULL GROUP BY cohort ORDER BY cohort")
    # One row per user and active day, with the user's age in days. Every measure below reads
    # this once; a lookup per user into events would time out without an index.
    active = """WITH active AS MATERIALIZED (SELECT DISTINCT u.user_id, DATE(u.signup_date) AS cohort,
        CAST(julianday(DATE(e.event_timestamp))-julianday(DATE(u.signup_date)) AS INTEGER) AS age
        FROM events e JOIN users u ON u.user_id=e.user_id
        WHERE DATE(u.signup_date) IS NOT NULL AND DATE(e.event_timestamp) IS NOT NULL) """
    days = (1, 7, 30)

    def mature(cohort, day):
        return (cutoff - date.fromisoformat(cohort)).days >= day

    def monday(cohort):
        value = date.fromisoformat(cohort)
        return str(value - timedelta(days=value.weekday()))

    counts = run(active + "SELECT cohort, age, COUNT(DISTINCT user_id) AS retained FROM active WHERE age IN (1,7,30) GROUP BY cohort, age")
    lookup = {(r['cohort'], r['age']): r['retained'] for r in counts}
    cohorts = []
    for row in rows:
        cells = []
        for day in days:
            observed = mature(row['cohort'], day)
            retained = lookup.get((row['cohort'], day), 0) if observed else None
            cells.append({"day": day, "eligible_users": row['users'] if observed else 0, "retained_users": retained, "rate": retained / row['users'] if observed else None})
        cohorts.append({"cohort": row['cohort'], "users": row['users'], "cells": cells})
    returned = run(active + "SELECT cohort, SUM(last>=1) AS day1, SUM(last>=7) AS day7, SUM(last>=30) AS day30 FROM (SELECT cohort, user_id, MAX(age) AS last FROM active GROUP BY cohort, user_id) GROUP BY cohort")
    rolling = []
    for day in days:
        denominator = sum(row['users'] for row in rows if mature(row['cohort'], day))
        numerator = sum(row[f'day{day}'] for row in returned if mature(row['cohort'], day))
        rolling.append({'day':day,'eligible_users':denominator,'retained_users':numerator,'rate':numerator/denominator if denominator else None})
    by_week = run(active + "SELECT cohort, age/7 AS week, COUNT(DISTINCT user_id) AS users FROM active WHERE age>=0 GROUP BY cohort, week")
    totals = defaultdict(int)
    retained_by_week = defaultdict(int)
    for row in by_week:
        totals[monday(row['cohort']), row['week']] += row['users']
        if row['week'] < 9 and mature(row['cohort'], row['week']*7+6):
            retained_by_week[monday(row['cohort']), row['week']] += row['users']
    weekly = [{'cohort': cohort, 'week': week, 'users': users} for (cohort, week), users in sorted(totals.items())]
    weekly_rates = []
    for week in range(9):
        eligible = defaultdict(int)
        for row in rows:
            if mature(row['cohort'], week*7+6):
                eligible[monday(row['cohort'])] += row['users']
        for cohort, users in sorted(eligible.items()):
            retained = retained_by_week[cohort, week]
            weekly_rates.append({'cohort': cohort, 'eligible_users': users, 'retained_users': retained, 'week': week, 'rate': retained/users})
    # Activation needs event names; the rest of retention does not.
    activation = {'eligible_users': 0, 'activated_users': None, 'rate': None}
    event = "'" + activation_event.replace("'", "''") + "'"
    # Without any such event a 0% activation rate would be invented, not measured.
    has_types = 'event_type' in schema['events'] and bool(run(f"SELECT 1 FROM events WHERE event_type={event} LIMIT 1"))
    if has_types:
        activation['eligible_users'] = run(f"SELECT COUNT(*) AS n FROM users WHERE DATE(signup_date,'+7 days')<='{through}'")[0]['n']
        activation['activated_users'] = run(f"""SELECT COUNT(DISTINCT u.user_id) AS n FROM events e JOIN users u ON u.user_id=e.user_id
            WHERE e.event_type={event} AND julianday(e.event_timestamp)>=julianday(u.signup_date)
            AND julianday(e.event_timestamp)<julianday(u.signup_date)+7 AND DATE(u.signup_date,'+7 days')<='{through}'""")[0]['n']
        if activation['eligible_users']:
            activation['rate'] = activation['activated_users']/activation['eligible_users']
    churn_cutoff=cutoff-timedelta(days=30)
    churn_start=churn_cutoff-timedelta(days=29)
    churn=run(f"""SELECT COUNT(*) AS eligible_users, COALESCE(SUM(last<='{churn_cutoff}'),0) AS churned_users FROM
        (SELECT user_id, MAX(DATE(event_timestamp)) AS last, MAX(DATE(event_timestamp) BETWEEN '{churn_start}' AND '{churn_cutoff}') AS baseline
        FROM events WHERE user_id IS NOT NULL AND DATE(event_timestamp) IS NOT NULL GROUP BY user_id) WHERE baseline=1""")[0]
    churn.update(rate=churn['churned_users']/churn['eligible_users'] if churn['eligible_users'] else None,baseline_start=str(churn_start),baseline_end=str(churn_cutoff),followup_end=through)
    return {"data_through": through, "timezone": "UTC", "definition": "Exact-day retention: users with any event on UTC day N after signup divided by signup cohort users. Immature cohorts are excluded. Observation completeness is inferred from the latest event date.", "cohorts": cohorts, 'rolling_retention':rolling,'weekly_activity_counts':weekly,
            'weekly_retention':weekly_rates,'activation':activation,'churn':churn,
            'activation_definition':f'Not available: this data has no event named {activation_event}. Choose the event that shows someone got value.' if not has_types else f'{activation_event} within seven elapsed days of signup; signup timestamps stored as dates are interpreted as UTC midnight. Only users with seven days of follow-up are eligible.',
            'churn_definition':'Users active in the baseline thirty days with no event in the following thirty days, divided by baseline active users. This is inactivity churn, not subscription cancellation.',
            'rolling_definition':'Return on day N or any later observed day among users whose signup + N is observed. Follow-up lengths vary; rates are not comparable across different observation cutoffs.', 'weekly_definition':'Distinct users active in seven-day age bins, grouped by Monday signup cohort. Counts only; incomplete age bins are not interpreted as retention rates.'}
