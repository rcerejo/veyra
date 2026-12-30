from math import erfc, sqrt

from app.database.sqlite import SQLiteAdapter
from app.metrics.activity import MetricSchemaError, require, unknown_event
from app.metrics.statistics import welch


def compare(control_n: int, control_x: int, treatment_n: int, treatment_x: int) -> dict:
    if not control_n or not treatment_n:
        return {'status': 'insufficient_data', 'effect': None, 'interval': None, 'p_value': None}
    c, t = control_x / control_n, treatment_x / treatment_n
    effect = t - c
    adequate = min(control_x, control_n-control_x, treatment_x, treatment_n-treatment_x) >= 10
    if not adequate:
        return {'status': 'insufficient_data', 'effect': effect, 'interval': None, 'p_value': None}
    se = sqrt(c*(1-c)/control_n + t*(1-t)/treatment_n)
    pooled = (control_x+treatment_x)/(control_n+treatment_n)
    null_se = sqrt(pooled*(1-pooled)*(1/control_n+1/treatment_n))
    p = erfc(abs(effect/null_se)/sqrt(2))
    return {'status': 'difference_detected' if p < .05 else 'inconclusive', 'effect': effect,
            'interval': [max(-1, effect-1.95996398454*se), min(1, effect+1.95996398454*se)], 'p_value': p}


def assignment_balance(control: int, treatment: int, expected_treatment: float | None) -> dict:
    if expected_treatment is None:
        return {'status': 'not_configured', 'p_value': None, 'expected_treatment_share': None}
    total = control + treatment
    expected = [total * (1 - expected_treatment), total * expected_treatment]
    if min(expected) < 5:
        return {'status': 'insufficient_data', 'p_value': None, 'expected_treatment_share': expected_treatment}
    statistic = sum((observed - target)**2 / target for observed, target in zip((control, treatment), expected))
    p = erfc(sqrt(statistic / 2))
    return {'status': 'mismatch' if p < .001 else 'passed', 'p_value': p, 'expected_treatment_share': expected_treatment}


def literal(value) -> str:
    return str(value) if isinstance(value, (int, float)) else "'" + str(value).replace("'", "''") + "'"


CONTROL_NAMES = {'control', 'baseline', 'original', 'holdout', 'ctrl', 'placebo'}


def two_groups(names: list[str], control: str | None) -> dict | None:
    """Which stored group is the control. Never guessed for names such as A and B."""
    if set(names) <= {'control', 'treatment'}:
        return {n: n for n in names}
    if len(names) != 2:
        return None
    chosen = [n for n in names if n == control] or [n for n in names if n.strip().casefold() in CONTROL_NAMES]
    return {n: 'control' if n == chosen[0] else 'treatment' for n in names} if len(chosen) == 1 else None


def unusable(assigned: list[dict], distinct_users: int) -> str | None:
    if any(r['invalid'] for r in assigned):
        return 'Some assignments have no user or no valid assignment timestamp.'
    if sum(r['assignments'] for r in assigned) != distinct_users:
        return 'Conflicting or duplicate assignments: some users are assigned more than once.'
    return None


def experiments(adapter: SQLiteAdapter, expected_treatment_share: float | None = None, conversion_event: str = 'purchase', window_days: int = 7, control: str | None = None) -> list[dict]:
    if not conversion_event.strip() or not 1 <= window_days <= 90:
        raise MetricSchemaError('Choose a conversion event and a window of 1–90 days')
    event_literal = "'" + conversion_event.replace("'", "''") + "'"
    schema = {t.name: {c.name for c in t.columns} for t in adapter.discover_schema()}
    required = {'experiments': {'experiment_id', 'experiment_name'}, 'experiment_assignments': {'experiment_id', 'user_id', 'variant', 'assigned_at'}, 'events': {'user_id', 'event_type', 'event_timestamp'}}
    require(schema, required, 'Experiment analysis')
    def run(sql):
        _, rows, truncated = adapter.execute_readonly(sql, 100000, 8)
        if truncated:
            raise MetricSchemaError('Experiment analysis exceeds the current row limit')
        return rows
    if not run(f'SELECT 1 FROM events WHERE event_type={event_literal} LIMIT 1'):
        raise unknown_event(adapter, conversion_event)
    listed = run('SELECT experiment_id, experiment_name FROM experiments')
    mature = f"julianday(a.assigned_at)+{window_days}<=(SELECT MAX(julianday(event_timestamp)) FROM events)"
    # Aggregate in SQLite so every assigned user contributes at most one outcome.
    rows = run(f"""WITH assigned AS MATERIALIZED (SELECT a.experiment_id, a.variant, a.user_id, COUNT(*) AS assignments,
            MAX(a.user_id IS NULL OR julianday(a.assigned_at) IS NULL) AS invalid, MAX(COALESCE({mature},0)) AS mature
            FROM experiment_assignments a GROUP BY a.experiment_id, a.variant, a.user_id),
        converted AS MATERIALIZED (SELECT DISTINCT a.experiment_id, a.variant, a.user_id FROM events e JOIN experiment_assignments a ON a.user_id=e.user_id
            WHERE e.event_type={event_literal} AND julianday(e.event_timestamp)>=julianday(a.assigned_at) AND julianday(e.event_timestamp)<julianday(a.assigned_at)+{window_days})
        SELECT a.experiment_id, a.variant, COUNT(*) AS users, SUM(a.assignments) AS assignments, MAX(a.invalid) AS invalid,
            SUM(a.mature) AS eligible, SUM(a.mature AND c.user_id IS NOT NULL) AS conversions
        FROM assigned a LEFT JOIN converted c ON c.experiment_id=a.experiment_id AND c.variant=a.variant AND c.user_id=a.user_id
        GROUP BY a.experiment_id, a.variant""")
    distinct = {str(r['experiment_id']): r['users'] for r in run('SELECT experiment_id, COUNT(DISTINCT user_id) AS users FROM experiment_assignments GROUP BY experiment_id')}
    output = []
    for experiment in listed:
        assigned = [r for r in rows if str(r['experiment_id']) == str(experiment['experiment_id'])]
        # One unusable experiment is explained on its own and never hides the others.
        names = sorted({str(r['variant']) for r in assigned})
        roles = two_groups(names, control)
        choose = roles is None and len(names) == 2
        reason = unusable(assigned, distinct.get(str(experiment['experiment_id']), 0)) or (None if roles is not None else
            f'Choose which group is the control: {names[0]} or {names[1]}.' if choose else f'Only experiments with two groups can be analyzed. This one has: {", ".join(names[:5])}.')
        experiment = {**experiment, 'group_names': {role: n for n, role in (roles or {}).items()}, 'choose_control': names if choose else []}
        if reason:
            output.append({**experiment, 'conversion_event': conversion_event, 'window_days': window_days, 'groups': {}, 'excluded_immature_users': 0,
                           'relative_lift': None, 'guardrails': [], 'warnings': [], 'assignment_balance': assignment_balance(0, 0, None),
                           'status': 'not_analyzable', 'reason': reason, 'effect': None, 'interval': None, 'p_value': None})
            continue
        assigned = [{**r, 'variant': roles[str(r['variant'])]} for r in assigned]
        sizes = {r['variant']: r['users'] for r in assigned}
        groups = {v: {'users': 0, 'conversions': 0} for v in ('control', 'treatment')}
        for r in assigned:
            groups[r['variant']] = {'users': r['eligible'], 'conversions': r['conversions']}
        c, t = groups['control'], groups['treatment']
        guardrails = []
        if {'session_id', 'user_id', 'session_start'} <= schema.get('sessions', set()):
            session_rows = run(f"""SELECT a.variant, a.user_id, COUNT(s.session_id) AS value
                FROM experiment_assignments a LEFT JOIN sessions s ON s.user_id=a.user_id
                AND julianday(s.session_start)>=julianday(a.assigned_at)
                AND julianday(s.session_start)<julianday(a.assigned_at)+{window_days}
                WHERE a.experiment_id={literal(experiment['experiment_id'])}
                AND {mature}
                GROUP BY a.variant, a.user_id""")
            values = {v: [float(r['value']) for r in session_rows if roles[str(r['variant'])] == v] for v in ('control', 'treatment')}
            guardrails.append({'metric': 'sessions_per_assigned_user', 'direction': 'higher_is_better', 'control_mean': sum(values['control'])/len(values['control']) if values['control'] else None, 'treatment_mean': sum(values['treatment'])/len(values['treatment']) if values['treatment'] else None, **welch(values['control'], values['treatment'])})
        balance = assignment_balance(sizes.get('control', 0), sizes.get('treatment', 0), expected_treatment_share)
        comparison = compare(c['users'], c['conversions'], t['users'], t['conversions'])
        if balance['status'] == 'mismatch':
            comparison.update(status='assignment_mismatch', interval=None, p_value=None)
            for guardrail in guardrails:
                guardrail.update(status='assignment_mismatch', interval=None, p_value=None)
        relative = ((t['conversions']/t['users'])/(c['conversions']/c['users'])-1) if c['users'] and t['users'] and c['conversions'] else None
        output.append({**experiment, 'conversion_event': conversion_event, 'window_days': window_days, 'groups': groups, 'excluded_immature_users': sum(r['users'] - r['eligible'] for r in assigned),
                       'relative_lift': relative, 'guardrails': guardrails,
                       'warnings': ['Randomization is not verified. Confirm assignment design before causal interpretation.', 'Use a prespecified metric and fixed analysis point; repeated testing and multiple comparisons inflate false positives.', 'Statistical significance does not establish practical importance.', 'Guardrail comparisons are exploratory and unadjusted for multiplicity.'] + ([] if guardrails else ['Session guardrail unavailable: compatible session fields are missing.']) + (['Missing assignments for one or both variants.'] if not len(sizes) == 2 else []),
                       'assignment_balance': balance, **comparison})
    return output
