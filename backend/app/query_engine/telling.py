"""Saying what was found, using only the rows, the plan and the definitions.

Every figure in these sentences is a cell of the result. Nothing here explains a cause: a change
is reported as a change.
"""
import re
from datetime import date, timedelta

from app.query_engine.analysis import add_up, slug
from app.query_engine.contracts import counted_table, date_place
from app.query_engine.naming import phrase
from app.query_engine.reading import periods_words

SIGN = {'gt': 'more than', 'gte': 'at least', 'lt': 'less than', 'lte': 'at most'}


def number(value, unit='number'):
    if value is None:
        return 'nothing'
    if isinstance(value, str):
        return value
    text = f'{value:,}' if isinstance(value, int) else f'{value:,.2f}' if unit == 'currency' or abs(value) >= 100 else f'{value:,.2f}'.rstrip('0').rstrip('.')
    return text + '%' if unit == 'percent' else text


def name(value):
    return '(not recorded)' if value is None else str(value)


def dates(window):
    """The exact first and last day."""
    last = (date.fromisoformat(window.end) - timedelta(days=1)).isoformat() if window.end else None
    if window.start and last:
        return window.start if window.start == last else f'{window.start} to {last}'
    return f'from {window.start}' if window.start else f'up to {last}'


def period(window, after_with=False):
    """The window as it reads in a sentence."""
    label = window.label
    if not label:
        return dates(window)
    if len(label) == 10 and label == window.start:
        return f'on {label}'
    if label.startswith('last ') and label[5:6].isdigit():
        label = f'the {label}'
    if label[:4].isdigit() and ' to ' in label:
        return label if after_with else f'from {label}'
    plain = after_with or ' to ' in label or label.split()[0] in ('last', 'this', 'since', 'before', 'after', 'through', 'today', 'yesterday', 'year', 'month', 'quarter')
    return label if plain else f'in {label}'


def said(filter_):
    listed = ' or '.join(number(int(v) if isinstance(v, float) and v == int(v) else v) if isinstance(v, (int, float)) else name(v) for v in filter_.values)
    if filter_.operator in SIGN:
        return f'{filter_.name.lower()} is {SIGN[filter_.operator]} {listed}'
    if filter_.operator == 'between':
        low, high = (filter_.values + [None])[:2]
        from app.schemas.analysis import Window
        return f"{filter_.name.lower()} {dates(Window(start=low, end=high))}"
    return f"{filter_.name.lower()} {'is not' if filter_.operator == 'not_in' else 'is'} {listed}"


def dated_by(plan, known):
    """Which of its two dates a period applies to, for the time between two events."""
    metric = known[plan.metrics[0]]
    if metric.kind != 'elapsed':
        return None
    table, column = date_place(metric).split('.')
    which = {'next': 'earlier '}.get(metric.pick, 'first ') if metric.first and table == metric.table else ''
    return which + phrase(column)


def gap_notes(metric, row, window=None, share=False):
    """Who is not in a figure for the time between two events, and for how many it runs backwards."""
    of = f' for {period(window, True)}' if window else ''
    notes, noun = [], phrase(counted_table(metric) if metric.first and metric.pick != 'next' else metric.table)
    if row['without']:
        what = 'no later one yet' if metric.pick == 'next' else f"no {metric.name.split(' to ', 1)[-1]}{' yet' * (not metric.since)}" if metric.first else 'only one of the two dates'
        effect = 'and still count among all of them' if share else f"so they are not in {'the figure' + of if of else 'this figure'}"
        notes.append(f"{row['without']:,} of {row['everyone']:,} {noun} have {what}, {effect}.")
    counted = row['everyone'] - (row['without'] or 0)
    if counted and row['same_day'] == counted:
        return notes, ['Both dates fall on the same day every time. This counts whole days, so it cannot show hours or minutes.']
    return notes, [f"In {row['backwards']:,} of the {counted:,} counted{of}, the second date is before the first, which counts as a negative number of days."] if row['backwards'] else []


def scope(plan, known):
    """What the figures cover, one line per choice."""
    spelled = lambda w: dates(w) if w.label in (None, dates(w)) else f'{w.label} ({dates(w)})'
    lines = [f"Period: {spelled(plan.window)}" + (f', by {by}' if (by := dated_by(plan, known)) else '') if plan.window else 'Period: all dates']
    if plan.compare:
        lines.append(f'Compared with: {spelled(plan.compare)}' + (f', averaged over {plan.compare_average} periods' if plan.compare_average else ''))
    lines += [f"{'Share of' if f.part else 'Only'} rows where {said(f)}" for f in plan.filters]
    lines += [f"{'Share of' if r.part else 'Only'} {r.label}" for r in plan.related]
    by = [s.name.lower() for s in plan.splits] + ([{'weekday': 'day of the week'}.get(plan.grain, plan.grain)] if plan.grain else [])
    if by and plan.show not in ('groups', 'group_share', 'top_share'):
        lines.append('Split by ' + ' and '.join(by))
    if plan.threshold and plan.threshold.on == 'value':
        lines.append(f"{'Share of ' + known[plan.metrics[0]].name.lower() + ' ' + limit_words(plan) + '%' if plan.show == 'share' else of_one(known[plan.metrics[0]], plan) + ' ' + limit_words(plan)}")
    return lines


def limit_words(plan):
    value = plan.threshold.value
    return periods_words((plan.threshold.operator, value if value % 1 else int(value)))


def of_one(metric, plan):
    """The name of a measure where each person has one figure, which is no average: "days from signup date to first order"."""
    alone = metric.kind == 'elapsed' and metric.first and metric.pick != 'next' and plan.show in ('groups', 'group_share')
    return re.sub(r'^\w+ days', 'Days', metric.name) if alone else metric.name


def having(metric, test, plan=None):
    """ "More than 3 visits", but "gross revenue of more than 1,000"."""
    return f'{test} {metric.name.lower()}' if metric.kind == 'count' else f'{(of_one(metric, plan) if plan else metric.name).lower()} of {test}'


def did(metric, test):
    """ "Took more than 30 days from signup date to first order", "had an order within 30 days of the signup date"."""
    if metric.kind != 'elapsed':
        return f'had {having(metric, test)}'
    begun, ending = metric.name.split(' days from ', 1)[-1].removesuffix(' on or after it').split(' to ', 1) if ' to ' in metric.name else ('', '')
    if metric.since and metric.pick == 'first' and test.startswith('at most') and ending:
        ending = ending.removeprefix('first ')
        return f"had {'an' if ending[0] in 'aeiou' else 'a'} {ending} within {test.removeprefix('at most ')} days of the {begun}"
    return f"took {test} days {metric.name.split(' days ', 1)[-1]}"


def reading(plan, known):
    """The whole question as it was read, in one sentence."""
    names = ' and '.join(known[m].name if i == 0 else known[m].name.lower() for i, m in enumerate(plan.metrics))
    text = {'share': f'Share of {names.lower()}', 'top_share': f'Share of {names.lower()} from the top {plan.rank.limit if plan.rank else ""}'.rstrip(), 'running': f'Running total of {names.lower()}',
        'growth': f'Change in {names.lower()} from one {plan.grain or "period"} to the next', 'mean': f'Average {names.lower()} per {plan.grain}'}.get(plan.show, names)
    by = [s.name.lower() for s in plan.splits] + ([{'weekday': 'day of the week'}.get(plan.grain, plan.grain)] if plan.grain and plan.show not in ('mean', 'growth') else [])
    if plan.show in ('groups', 'group_share'):
        text = f"{'How many' if plan.show == 'groups' else 'Share of all'} {plan.splits[0].name.lower()}s with {having(known[plan.metrics[0]], limit_words(plan), plan)}"
    elif by and plan.show != 'top_share':
        text += ' for each ' + ' and '.join(by)
    parts = [lead + ' and '.join(said(f) for f in chosen) for lead, chosen in (('only where ', [f for f in plan.filters if not f.part]), ('counting those where ', [f for f in plan.filters if f.part])) if chosen]
    parts += [f"{'counting' if r.part else 'only'} {r.label}" for r in plan.related]
    if plan.threshold and plan.show not in ('groups', 'group_share'):
        parts.append(f"{'change of' if plan.threshold.on == 'change' else 'only'} {limit_words(plan)}{'%' * (plan.show == 'share')}")
    if plan.rank and plan.show != 'top_share':
        order = ('highest' if plan.rank.descending else 'lowest') if plan.rank.by == 'value' else ('largest rise' if plan.rank.descending else 'largest fall') + (' in percent' if plan.rank.by == 'percent' else '')
        n = plan.rank.limit
        parts.append((f'{order} first' if not n else f'only the {order}' if n == 1 else f'the {n} with the {order}') + (f' within each {plan.rank.within.lower()}' if plan.rank.within else ''))
    spelled = lambda w: dates(w) if w.label in (None, '', dates(w)) else f'{w.label} ({dates(w)})'
    if plan.window or not any(r.window for r in plan.related):
        by = dated_by(plan, known)
        parts.append((f'{by} in ' if by else '') + spelled(plan.window) if plan.window else 'all dates')
    if plan.compare:
        parts.append(f'compared with {spelled(plan.compare)}' + (f', averaged over {plan.compare_average} periods' if plan.compare_average else ''))
    return ', '.join([text, *parts]) + '.'


def labels(plan, known):
    found = {slug(s.name): s.name for s in plan.splits}
    if plan.grain:
        found[plan.grain] = {'weekday': 'Day of the week'}.get(plan.grain, plan.grain.capitalize())
    for m in plan.metrics:
        found |= {slug(m): known[m].name, slug(m) + '_before': f"{known[m].name}, {plan.compare.label if plan.compare and plan.compare.label else 'before'}", slug(m) + '_of_all': f'{known[m].name}, all', 'average_' + slug(m): f'Average {known[m].name.lower()}'}
    return found | {'change': 'Change', 'change_percent': 'Change (%)', 'share_percent': 'Share (%)', 'running_total': 'Running total'}


def moved(change, percent, unit):
    if change is None or change == 0:
        return 'no change'
    way = 'up' if change > 0 else 'down'
    if unit == 'percent':
        return f'{way} {number(abs(change))} percentage points'
    return f'{way} {number(abs(change), unit)}' + (f' ({number(abs(percent))}%)' if percent is not None else '')


def unfinished(plan, today):
    """A period that has only begun has less in it. Say so beside a comparison with a whole one."""
    now, before = plan.window, plan.compare
    if not (now and before and now.start and now.end and now.start <= today.isoformat() < (date.fromisoformat(now.end) - timedelta(days=1)).isoformat()) or plan.compare_average:
        return ''
    unit = {'this month': 'month', 'this quarter': 'quarter', 'this year': 'year'}.get(now.label)
    return f' {period(now, True)[0].upper()}{period(now, True)[1:]} is not over, so it has fewer days to count than {period(before, True)}.' + (f' For equal lengths, ask for "{unit} to date vs last {unit}".' if unit else '')


def tell(plan, known, rows, today):
    """One or two sentences with the main figures."""
    metric = known[plan.metrics[0]]
    main, unit = slug(metric.id), metric.unit
    by = dated_by(plan, known)
    where = (f' with {by}' if by else '') + f' {period(plan.window)}' if plan.window else ' over all dates' if unit != 'date' else ''
    narrowed = ', where ' + ' and '.join(said(f) for f in plan.filters if not f.part) if any(not f.part for f in plan.filters) else ''
    narrowed += ''.join(f', {r.label}' for r in plan.related if not r.part)
    if not rows:
        return f'No rows match{where}{narrowed}.'
    first = rows[0]
    groups = [slug(s.name) for s in plan.splits] + ([plan.grain] if plan.grain else [])
    called = lambda row: ' / '.join(name(row[g]) for g in groups)
    if plan.show == 'groups':
        count = next(iter(first.values()))
        test = limit_words(plan)
        return f'{number(count)} {plan.splits[0].name.lower()}{"" if count == 1 else "s"} {did(metric, test)}{where}{narrowed}.'
    if plan.show == 'group_share':
        people = slug(plan.splits[0].name) + 's'
        test = limit_words(plan)
        return f"{number(first['share_percent'])}% of {'' if narrowed or where and plan.window else 'all '}{plan.splits[0].name.lower()}s {did(metric, test)}{where}{narrowed}: {number(first[people])} of {number(first[people + '_of_all'])}."
    if plan.show == 'top_share':
        return f"The top {plan.rank.limit} by {metric.name.lower()} made up {number(first['share_percent'])}% of it{where}{narrowed}: {number(first[main], unit)} of {number(first[main + '_of_all'], unit)}."
    if plan.show == 'share' and not groups:
        part = ' and '.join([*[said(f) for f in plan.filters if f.part], *[r.label for r in plan.related if r.part]])
        return f"{number(first['share_percent'])}% of {metric.name.lower()}{where}{narrowed}: {number(first[main], unit)} of {number(first[main + '_of_all'], unit)}, counting {part}."
    if plan.show == 'mean':
        value = 'average_' + main
        lead = f'Average {metric.name.lower()} per {plan.grain}{where}{narrowed}: {number(first[value], unit)}.' if len(rows) == 1 else f'Average {metric.name.lower()} per {plan.grain}, for {len(rows)} groups{where}{narrowed}.'
        whole = add_up(known, plan.metrics[0]) and plan.grain != 'weekday'
        return lead + (f' Every {plan.grain} counts, including any with none.' if whole else f' Each {plan.grain} with data counts once.')
    if not groups:
        if all(v is None for v in first.values()):
            return f'There is no {metric.name.lower()} to report{where}{narrowed}: nothing was recorded, which is not the same as zero.' if unit != 'percent' else f'{metric.name} cannot be worked out{where}{narrowed}: there is nothing to divide by.'
        if plan.compare:
            before = first[main + '_before']
            if first['change'] is None:
                empty = [period(w) for w, v in ((plan.window, first[main]), (plan.compare, before)) if v is None]
                known_ = f' It was {number(first[main] if before is None else before, unit)} {period(plan.window if before is None else plan.compare)}.' if len(empty) == 1 else ''
                return f'{metric.name} cannot be compared{narrowed}: there is none to report {" or ".join(empty)}.{known_}'
            text = f'{metric.name} was {number(first[main], unit)}{where}{narrowed}, compared with {number(before, unit)} {period(plan.compare)}: {moved(first["change"], first["change_percent"], unit)}.' + unfinished(plan, today)
            return text
        text = f'{metric.name}{where}{narrowed}: {number(first[main], unit)}.'
        for other in plan.metrics[1:]:
            text += f' {known[other].name}: {number(first[slug(other)], known[other].unit)}.'
        return text
    by = ' and '.join([s.name.lower() for s in plan.splits] + ([plan.grain] if plan.grain else []))
    if plan.compare:
        order = [r for r in rows if r['change'] is not None]
        if not order:
            return f'{metric.name} by {by}{where}{narrowed}: {len(rows)} rows.'
        up, down = max(order, key=lambda r: r['change']), min(order, key=lambda r: r['change'])
        lead = f'{metric.name} by {by}{where} compared with {period(plan.compare, True)}{narrowed}.'
        if plan.rank:
            row = rows[0]
            if plan.rank.by == 'value':
                return f'{lead} {"Highest" if plan.rank.descending else "Lowest"}: {called(row)} with {number(row[main], unit)}, from {number(row[main + "_before"], unit)}.' + unfinished(plan, today)
            return f"{lead} First: {called(row)}, {moved(row['change'], row['change_percent'], unit)}, to {number(row[main], unit)}." + unfinished(plan, today)
        parts = []
        if up['change'] > 0:
            parts.append(f"largest rise: {called(up)}, {moved(up['change'], up['change_percent'], unit)}")
        if down['change'] < 0:
            parts.append(f"largest fall: {called(down)}, {moved(down['change'], down['change_percent'], unit)}")
        text = '; '.join(parts) or 'no change in any group'
        return f'{lead} {text[0].upper()}{text[1:]}.' + unfinished(plan, today)
    value = {'share': 'share_percent', 'running': 'running_total', 'growth': 'change_percent'}.get(plan.show, main)
    shown = 'percent' if value in ('share_percent', 'change_percent') else unit
    noun = {'share': f'Share of {metric.name.lower()}', 'running': f'Running total of {metric.name.lower()}', 'growth': f'Change in {metric.name.lower()} from one {plan.grain} to the next'}.get(plan.show, metric.name)
    lead = f'{noun} by {by}{where}{narrowed}.'
    if plan.rank:
        value, shown = {'change': ('change', unit), 'percent': ('change_percent', 'percent')}.get(plan.rank.by, (value, shown))
        return f'{lead} {"Highest" if plan.rank.descending else "Lowest"}: {called(first)} with {number(first[value], shown)}.'
    if plan.show == 'running':
        return f'{lead} It reaches {number(rows[-1][value], shown)} by {called(rows[-1])}.'
    real = [r for r in rows if isinstance(r[value], (int, float))]
    if not real:
        return f'{lead} {len(rows)} rows.'
    # A month that has only begun is not "the lowest month".
    current = {'day': today.isoformat(), 'month': today.isoformat()[:7], 'year': str(today.year), 'quarter': f'{today.year}-Q{(today.month + 2) // 3}', 'week': (today - timedelta(days=today.weekday())).isoformat()}.get(plan.grain)
    open_ = [r for r in real if current and r[plan.grain] == current]
    note = f' {current} is not over and is left out of this comparison.' if open_ and len(real) > len(open_) else ''
    real = [r for r in real if r not in open_] or real
    top, low = max(real, key=lambda r: r[value]), min(real, key=lambda r: r[value])
    if len(rows) == 1:
        return f'{lead} {called(top)}: {number(top[value], shown)}.'
    return f'{lead} Highest: {called(top)} with {number(top[value], shown)}. Lowest: {called(low)} with {number(low[value], shown)}.{note}'


def tell_rows(columns, rows, headings):
    """The same for an answer that did not come from an analysis plan."""
    title = lambda c: headings.get(c, c.replace('_', ' ').capitalize())
    if not rows:
        return 'No rows match.'
    if len(rows) == 1 and len(columns) <= 4:
        return '; '.join(f'{title(c)}: {number(rows[0][c]) if rows[0][c] is not None else "nothing recorded"}' for c in columns) + '.'
    values = [c for c in columns if any(isinstance(r[c], (int, float)) for r in rows) and all(r[c] is None or isinstance(r[c], (int, float)) for r in rows)]
    if len(columns) == 2 and values == columns[1:]:
        real = [r for r in rows if r[columns[1]] is not None]
        top, low = max(real, key=lambda r: r[columns[1]]), min(real, key=lambda r: r[columns[1]])
        return f'{len(rows)} rows. Highest {title(columns[1]).lower()}: {name(top[columns[0]])} with {number(top[columns[1]])}. Lowest: {name(low[columns[0]])} with {number(low[columns[1]])}.'
    if len(columns) <= 4:
        return f"{len(rows)} rows. First: {', '.join(number(rows[0][c]) if rows[0][c] is not None else name(None) for c in columns)}."
    return f'{len(rows)} rows.' if len(rows) > 1 else '1 row.'
