from pydantic import BaseModel, Field

from app.database.sqlite import SQLiteAdapter
from app.metrics.activity import MetricSchemaError


class FunnelRequest(BaseModel):
    steps: list[str] = Field(min_length=2, max_length=8)
    window_days: int = Field(default=7, ge=1, le=90)


def funnel(adapter: SQLiteAdapter, request: FunnelRequest) -> dict:
    schema = {t.name: {c.name for c in t.columns} for t in adapter.discover_schema()}
    if not {'user_id', 'event_type', 'event_timestamp'} <= schema.get('events', set()):
        raise MetricSchemaError('Funnels require events.user_id, event_type, and event_timestamp')
    if any(not step.strip() for step in request.steps):
        raise ValueError('Funnel steps cannot be blank')
    names = ["'" + step.replace("'", "''") + "'" for step in request.steps]
    window = request.window_days
    # Each user's first entry anchors the window; each later step is the earliest match after
    # the previous one. Doing this in SQLite avoids loading every event.
    parts = [f"""entries AS MATERIALIZED (SELECT user_id, event_type, julianday(event_timestamp) AS at FROM events
            WHERE user_id IS NOT NULL AND event_type IN ({','.join(dict.fromkeys(names))}) AND julianday(event_timestamp) IS NOT NULL)""",
        f"anchors AS MATERIALIZED (SELECT user_id, MIN(at) AS at FROM entries WHERE event_type={names[0]} GROUP BY user_id)",
        f"step0 AS MATERIALIZED (SELECT user_id, at, at AS anchor FROM anchors WHERE at+{window}<=(SELECT MAX(julianday(event_timestamp)) FROM events WHERE user_id IS NOT NULL))"]
    for i, name in enumerate(names[1:], 1):
        parts.append(f"""step{i} AS MATERIALIZED (SELECT p.user_id, MIN(e.at) AS at, p.anchor FROM entries e JOIN step{i-1} p ON e.user_id=p.user_id
            WHERE e.event_type={name} AND e.at>p.at AND e.at<=p.anchor+{window} GROUP BY p.user_id, p.anchor)""")
    totals = ', '.join(f'(SELECT COUNT(*) FROM step{i}) AS n{i}' for i in range(len(names)))
    row = adapter.execute_readonly(f"WITH {', '.join(parts)} SELECT (SELECT COUNT(*) FROM anchors) AS entered, {totals}", 1, 8)[1][0]
    counts = [row[f'n{i}'] for i in range(len(names))]
    return {
        'window_days': request.window_days,
        'excluded_immature_users': row['entered'] - counts[0],
        'definition': 'Unique users entering at their first occurrence of step 1. Subsequent steps must occur strictly later, within the window from entry. Only fully observed windows are eligible; completeness is inferred from the latest event.',
        'steps': [{'event': step, 'users': counts[i], 'conversion_rate': counts[i] / counts[0] if counts[0] else None, 'step_conversion_rate': counts[i] / counts[i-1] if i and counts[i-1] else (1.0 if not i and counts[0] else None), 'drop_off_users': counts[i-1] - counts[i] if i else 0} for i, step in enumerate(request.steps)],
    }
