"""Turning a checked analysis plan into one read-only SELECT.

Every measure in a plan is worked out by its own grouped query, so joining two tables can never
multiply a total, and the results are then lined up by group. The SQL depends only on the plan,
the definitions and the schema: the same plan always gives the same query.
"""
from datetime import date

from app.query_engine.contracts import DefinitionError, Definitions, check_metric, counted_table, date_place, key, reach, route
from app.query_engine.naming import phrase, tokens, words
from app.query_engine.semantic import months_from

COMPARE = {'gt': '>', 'gte': '>=', 'lt': '<', 'lte': '<='}
STEP = {'day': ('day', 1), 'week': ('day', 7), 'month': ('month', 1), 'quarter': ('month', 3), 'year': ('month', 12)}
ADDS_UP = ('count', 'sum')


class PlanError(DefinitionError):
    """A well-formed plan that this data cannot answer."""


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def field(place):
    return '.'.join(quote(p) for p in place.split('.', 1))


def literal(value):
    if isinstance(value, bool) or value is None:
        raise PlanError('That value cannot be compared.')
    return repr(value) if isinstance(value, (int, float)) else "'" + value.replace("'", "''") + "'"


def bucket(grain, column):
    if grain == 'weekday':
        days = ' '.join(f"WHEN '{i}' THEN '{d}'" for i, d in enumerate('Sunday Monday Tuesday Wednesday Thursday Friday Saturday'.split()))
        return f"CASE STRFTIME('%w', {column}) {days} END"
    return {'day': f'DATE({column})', 'week': f"DATE({column}, 'weekday 0', '-6 days')", 'month': f"STRFTIME('%Y-%m', {column})",
        'quarter': f"STRFTIME('%Y', {column}) || '-Q' || ((CAST(STRFTIME('%m', {column}) AS INTEGER) + 2) / 3)", 'year': f"STRFTIME('%Y', {column})"}[grain]


def position(grain, label):
    """A whole number for a period label, one apart for neighbours."""
    year = f'CAST(SUBSTR({label}, 1, 4) AS INTEGER)'
    return {'year': year, 'quarter': f'({year} * 4 + CAST(SUBSTR({label}, 7, 1) AS INTEGER))', 'month': f'({year} * 12 + CAST(SUBSTR({label}, 6, 2) AS INTEGER))',
        'week': f'(CAST(JULIANDAY({label}) - 0.5 AS INTEGER) / 7)', 'day': f'CAST(JULIANDAY({label}) - 0.5 AS INTEGER)'}[grain]


def shift(day, unit, count):
    from datetime import timedelta
    day = date.fromisoformat(day)
    return (day + timedelta(days=count) if unit == 'day' else months_from(day, count)).isoformat()


def between(column, window):
    if window is None:
        return []
    return [f"{column} >= '{window.start}'"] * bool(window.start) + [f"{column} < '{window.end}'"] * bool(window.end)


def slug(name):
    return '_'.join(words(name)) or 'value'


def add_up(definitions, name):
    """Whether totals of groups give the total of everything, as sums do and averages do not."""
    metric = definitions[name]
    if metric.kind == 'difference':
        return add_up(definitions, metric.of) and add_up(definitions, metric.minus)
    return metric.kind in ADDS_UP


def counts(definitions, name):
    """Whether having no rows makes a measure zero, as for a total, and not unknown, as for an average or a rate."""
    metric = definitions[name]
    if metric.kind == 'difference':
        return counts(definitions, metric.of) and counts(definitions, metric.minus)
    return metric.kind in (*ADDS_UP, 'count_distinct', 'first')


class Source:
    """One table and the joins up from it."""
    def __init__(self, catalog, table, filtered=()):
        self.catalog, self.table, self.steps, self.filtered = catalog, table, [], filtered

    def column(self, place):
        owner = place.split('.', 1)[0]
        path = route(self.catalog, self.table, owner)
        if path is None:
            raise PlanError(f'{phrase(self.table).capitalize()} cannot be linked to {phrase(owner)}.')
        for step in path:
            if step not in self.steps:
                self.steps.append(step)
        return field(place)

    def guards(self):
        """Conditions that drop rows belonging to something a saved row filter leaves out.

        A bill of a left-out patient is left out too, whether or not the question names patients.
        A bill that belongs to no patient stays, as on the dashboards.
        """
        found = []
        for table in self.filtered:
            if table == self.table or table not in self.catalog.tables:
                continue
            try:
                path = route(self.catalog, self.table, table)
            except DefinitionError as exc:
                raise PlanError(f'A saved row filter is on {phrase(table)}. {exc} Turn the filter off for this question.') from exc
            if path:
                child, pairs, _ = path[-1]
                found.append(f"({self.column(f'{child}.{pairs[0][0]}')} IS NULL OR {self.column(f'{table}.{pairs[0][1]}')} IS NOT NULL)")
        return found

    def sql(self):
        joins = [f"LEFT JOIN {quote(parent)} ON {' AND '.join(f'{field(f'{child}.{a}')} = {field(f'{parent}.{b}')}' for a, b in pairs)}" for child, pairs, parent in self.steps]
        return ' '.join([f'FROM {quote(self.table)}', *joins])


def test(filter_, column):
    if filter_.operator in COMPARE:
        return f'{column} {COMPARE[filter_.operator]} {literal(filter_.values[0])}'
    if filter_.operator == 'between':
        low, high = (filter_.values + [None])[:2]
        return ' AND '.join([f'{column} >= {literal(low)}'] * (low is not None) + [f'{column} < {literal(high)}'] * (high is not None))
    named = [literal(v) for v in filter_.values if v is not None]
    listed = f"{column} IN ({', '.join(named)})" if len(named) > 1 else f'{column} = {named[0]}' if named else ''
    if filter_.operator == 'in':
        return f"({' OR '.join(filter(None, [listed, f'{column} IS NULL']))})" if None in filter_.values else listed
    # Leaving out "Enterprise" keeps rows where nothing is recorded.
    kept = f"{column} NOT IN ({', '.join(named)})" if len(named) > 1 else f'{column} <> {named[0]}' if named else ''
    if None in filter_.values:
        return ' AND '.join(filter(None, [kept, f'{column} IS NOT NULL']))
    return f'({kept} OR {column} IS NULL)'


class Compiler:
    def __init__(self, analysis, catalog, definitions, today, filtered=()):
        self.plan, self.catalog, self.today, self.filtered = analysis, catalog, today, tuple(filtered)
        self.check()
        self.known = Definitions(definitions.metrics.values(), definitions.dimensions, definitions.segments, analysis.local)
        self.dates, self.used = [], []
        for metric in analysis.local:
            check_metric(metric, catalog)

    def check(self):
        """A plan can come back from a browser, so every name in it is looked up again."""
        places = [p for item in [*self.plan.splits, *self.plan.filters, *[f for r in self.plan.related for f in r.filters]] for p in item.columns]
        for place in [*places, *[f'{t}.' for r in self.plan.related for t in (r.entity, r.table)]]:
            table, _, column = place.partition('.')
            if table not in self.catalog.tables or column and column not in {c.name for c in self.catalog.tables[table].columns}:
                raise PlanError(f'There is no {place.rstrip(".")} in this database.')

    # ---------------------------------------------------------------- one measure

    def home(self, metric, places):
        """The table to read a measure from, so that every split and filter can be reached."""
        try:
            missing = [p for p in places if reach(self.catalog, metric.table, p[1]) is None]
        except DefinitionError as exc:
            raise PlanError(str(exc)) from exc
        if not missing:
            return metric, metric.table
        if metric.kind == 'count_distinct':
            # Counting different people is not changed by reading more detailed rows.
            fits = [t for t in self.catalog.tables if t != metric.table and route(self.catalog, t, metric.table) is not None
                    and all(reach(self.catalog, t, p[1]) for p in places)]
            if len(fits) == 1:
                return metric, fits[0]
        if metric.detail:
            return self.home(self.known[metric.detail], places)
        raise PlanError(f'{metric.name} cannot be split or filtered by {" or ".join(dict.fromkeys(p[0].lower() for p in missing))}: '
            f'one row of {phrase(metric.table)} is not linked to one {missing[0][0].lower()} in this database.')

    def splits(self, source):
        """(alias, expression) for every group column."""
        found = []
        for split in self.plan.splits:
            place = reach(self.catalog, source.table, split.columns)
            table, column = place.split('.', 1)
            found.append((slug(split.name), source.column(place)))
            keys = [c.name for c in self.catalog.tables[table].columns if c.primary_key]
            if {'name', 'title'} & set(words(column)) and len(keys) == 1 and tokens(column) - {'name', 'title'} <= tokens(table):
                # Two customers may share a name; they stay two customers.
                found.append((slug(keys[0]), source.column(f'{table}.{keys[0]}')))
        return found

    def related(self, source, condition):
        keys = [c.name for c in self.catalog.tables[condition.entity].columns if c.primary_key]
        path = route(self.catalog, condition.table, condition.entity)
        if len(keys) != 1 or not path:
            raise PlanError(f'{phrase(condition.table).capitalize()} cannot be linked to {phrase(condition.entity)}.')
        inner = Source(self.catalog, condition.table, self.filtered)
        metric = self.known[condition.metric] if condition.metric else None
        child, pairs, _ = path[-1]
        person = inner.column(f'{child}.{pairs[0][0]}')
        where = [f'{person} IS NOT NULL']
        for rule in metric.only if metric else []:
            where.append(test(as_filter(rule), inner.column(f'{rule.table}.{rule.column}')))
        for item in condition.filters:
            place = reach(self.catalog, condition.table, item.columns)
            if place is None:
                raise PlanError(f'{phrase(condition.table).capitalize()} cannot be filtered by {item.name.lower()}.')
            where.append(test(item, inner.column(place)))
        if condition.window:
            stamp = date_place(metric) if metric else self.date_of(condition.table)
            self.dates.append(stamp)
            where += between(inner.column(stamp), condition.window)
        where += inner.guards()
        having, negated = '', condition.negated
        if condition.operator:
            sign, count = {'eq': '='}.get(condition.operator) or COMPARE[condition.operator], condition.count
            if condition.operator in ('lt', 'lte'):
                # "Fewer than three" includes those with none, who have no rows to count.
                sign, negated = {'lt': '>=', 'lte': '>'}[condition.operator], not negated
            having = f' GROUP BY {person} HAVING COUNT(*) {sign} {count}'
        return f"{source.column(f'{condition.entity}.{keys[0]}')} {'NOT IN' if negated else 'IN'} (SELECT {person} {inner.sql()} WHERE {' AND '.join(where)}{having})"

    def date_of(self, table):
        from app.query_engine.compositional import CoverageError, date_field
        try:
            return f'{table}.{date_field(self.catalog, table).column}'
        except CoverageError as exc:
            raise PlanError(str(exc)) from exc

    def measure(self, name, window, whole=False):
        """([(alias, expression)], value, source and conditions) of one stored measure."""
        plan = self.plan
        filters = [f for f in plan.filters if not (whole and f.part)]
        related = [r for r in plan.related if not (whole and r.part)]
        places = [(s.name, s.columns) for s in plan.splits] + [(f.name, f.columns) for f in filters]
        metric = self.known[name]
        if metric.kind in ('returning', 'first'):
            return self.cohort(metric, window, places, filters, related)
        if metric.kind == 'elapsed' and metric.first:
            groups, gap, text, where = self.first_gap(metric, window, places, filters, related)
            return self.summed(metric.summary, groups, gap, text, [*where, f'{gap} IS NOT NULL'])
        metric, table = self.home(metric, places)
        if metric.id not in self.used:
            self.used.append(metric.id)
        source = Source(self.catalog, table, self.filtered)
        groups = self.splits(source)
        where = [test(as_filter(r), source.column(f'{r.table}.{r.column}')) for r in metric.only]
        where += [test(f, source.column(reach(self.catalog, table, f.columns))) for f in filters]
        where += [self.related(source, r) for r in related]
        where += source.guards()
        if window or plan.grain:
            stamp = date_place(metric) or self.date_of(metric.table)
            self.dates.append(stamp)
            stamp = source.column(stamp)
            where += between(stamp, window)
            if plan.grain:
                groups.append((plan.grain, bucket(plan.grain, stamp)))
                where += [f'{stamp} IS NOT NULL'] * (window is None)
        column = source.column(f'{metric.table}.{metric.column}') if metric.column else None
        if metric.kind == 'repeat':
            inner = self.select([*groups, ('person', column), ('times', 'COUNT(*)')], source, [*where, f'{column} IS NOT NULL'], len(groups) + 1)
            return [(a, quote(a)) for a, _ in groups], '100.0 * SUM(times >= 2) / COUNT(*)', f'FROM ({inner})', []
        if metric.kind == 'elapsed':
            self.dates.append(f'{metric.table}.{metric.column}')
            return self.summed(metric.summary, groups, self.days(source.column(date_place(metric)), column), source, where)
        if metric.kind == 'median':
            return self.summed('median', groups, column, source, where)
        value = {'count': 'COUNT(*)', 'sum': f'SUM({column})', 'average': f'AVG({column})', 'max': f'MAX({column})', 'min': f'MIN({column})', 'count_distinct': f'COUNT(DISTINCT {column})'}[metric.kind]
        return groups, value, source.sql(), where

    @staticmethod
    def days(start, end):
        return f'CAST(JULIANDAY(DATE({end})) - JULIANDAY(DATE({start})) AS INTEGER)'

    def summed(self, how, groups, column, source, where):
        """One figure for a column or expression: its average, middle, highest or lowest value."""
        if how == 'median':
            over = f"PARTITION BY {', '.join(e for _, e in groups)} " if groups else ''
            inner = self.select([*groups, ('amount', column), ('place', f'ROW_NUMBER() OVER ({over}ORDER BY {column})'), ('n', f"COUNT(*) OVER ({over.strip()})")], source, [*where, f'{column} IS NOT NULL'])
            return [(a, quote(a)) for a, _ in groups], 'AVG(amount)', f'FROM ({inner})', ['place IN ((n + 1) / 2, (n + 2) / 2)']
        return groups, f"{ {'average': 'AVG', 'max': 'MAX', 'min': 'MIN'}[how]}({column})", source if isinstance(source, str) else source.sql(), where

    def first_gap(self, metric, window, places, filters, related):
        """Days to somebody's first, second, third or last row, or from each of their rows to the next.

        One row for everyone who has the starting date, also when the second date has not come yet.
        """
        if metric.id not in self.used:
            self.used.append(metric.id)
        begins, ends = date_place(metric), f'{metric.table}.{metric.column}'
        same = begins.split('.')[0] == metric.table
        self.dates += [begins, ends]
        inner, source = Source(self.catalog, metric.table, self.filtered), Source(self.catalog, counted_table(metric), self.filtered)
        for name, columns in places:
            if reach(self.catalog, source.table, columns) is None:
                raise PlanError(f'{metric.name} cannot be split or filtered by {name.lower()}: it is worked out for each {phrase(source.table)} row, which is not linked to one {name.lower()}.')
        child, pairs, _ = route(self.catalog, metric.table, source.table)[-1]
        person, at = inner.column(f'{child}.{pairs[0][0]}'), inner.column(ends)
        keep = [f'{person} IS NOT NULL', *[test(as_filter(r), inner.column(f'{r.table}.{r.column}')) for r in metric.only], *inner.guards()]
        if metric.since:
            keep.append(f'DATE({at}) >= DATE({inner.column(begins)})')
        rows = f"{inner.sql()} WHERE {' AND '.join(keep)}"
        if metric.pick == 'next':
            waits = f'SELECT {person} AS person, {at} AS started, LEAD({at}) OVER (PARTITION BY {person} ORDER BY {at}) AS ended {rows}'
        elif metric.pick in ('second', 'third'):
            place = {'second': 2, 'third': 3}[metric.pick]
            waits = f'SELECT person, MIN(at) AS started, MAX(CASE WHEN place = {place} THEN at END) AS ended FROM (SELECT {person} AS person, {at} AS at, ROW_NUMBER() OVER (PARTITION BY {person} ORDER BY {at}) AS place {rows}) GROUP BY person'
        else:
            last = f'CASE WHEN COUNT(*) > 1 THEN MAX({at}) END' if same else f'MAX({at})'
            waits = f"SELECT {person} AS person, {f'MIN({at}) AS started, ' * same}{last if metric.pick == 'last' else f'MIN({at})'} AS ended {rows} GROUP BY 1"
        started, groups = quote('waits') + '."started"' if same else source.column(begins), self.splits(source)
        where = [test(f, source.column(reach(self.catalog, source.table, f.columns))) for f in filters] + [self.related(source, r) for r in related]
        where += [f'{started} IS NOT NULL'] * same + between(started, window) + source.guards()
        if self.plan.grain:
            groups.append((self.plan.grain, bucket(self.plan.grain, started)))
        text = f"{source.sql()} LEFT JOIN ({waits}) AS waits ON {quote('waits')}.\"person\" = {field(f'{source.table}.{pairs[0][1]}')}"
        return groups, self.days(started, f'{quote("waits")}."ended"'), text, where

    def gaps(self):
        """For times between two dates, in each period: a query for how many have no second date, and how many run backwards."""
        found, plan = [], self.plan
        for name in plan.metrics:
            metric = self.known[name]
            if metric.kind != 'elapsed':
                continue
            for window in (plan.window, plan.compare) if plan.compare else (plan.window,):
                whole = Compiler(plan.model_copy(update={'splits': [], 'grain': None}), self.catalog, self.known, self.today, self.filtered)
                if metric.first:
                    _, gap, text, where = whole.first_gap(metric, window, [(f.name, f.columns) for f in plan.filters], plan.filters, plan.related)
                else:
                    whole.known.metrics[name] = metric.model_copy(update={'summary': 'average'})
                    _, average, text, where = whole.measure(name, window)
                    gap = average.removeprefix('AVG')
                found.append((name, window, self.select([('everyone', 'COUNT(*)'), ('without', f'SUM({gap} IS NULL)'), ('backwards', f'SUM({gap} < 0)'), ('same_day', f'SUM({gap} = 0)')], text, where)))
        return found

    def cohort(self, metric, window, places, filters, related):
        """People counted from a first row or a signup date, and whether they came back in time."""
        if metric.id not in self.used:
            self.used.append(metric.id)
        path = next(((pairs, parent) for pairs, parent in self.links(metric.table) if len(pairs) == 1 and pairs[0][0] == metric.column), None)
        own = [test(as_filter(r), field(f'later.{r.column}')) for r in metric.only]
        self.dates.append(date_place(metric))
        if metric.kind == 'first' or metric.start == 'first':
            if path is None:
                raise PlanError(f'{metric.name}: {metric.table}.{metric.column} is not a link to one table.')
            source = Source(self.catalog, path[1], self.filtered)
            person, started = quote('firsts') + '."person"', quote('firsts') + '."started"'
            keep = [f'{field(f"{metric.table}.{metric.column}")} IS NOT NULL', *[test(as_filter(r), field(f'{r.table}.{r.column}')) for r in metric.only]]
            first = f"(SELECT {field(f'{metric.table}.{metric.column}')} AS person, MIN({field(date_place(metric))}) AS started FROM {quote(metric.table)} WHERE {' AND '.join(keep)} GROUP BY 1) AS firsts"
        else:
            source = Source(self.catalog, metric.start.split('.')[0], self.filtered)
            person, started, first = source.column(f'{source.table}.{path[0][0][1]}'), source.column(metric.start), None
            self.dates.append(metric.start)
        for name, columns in places:
            if reach(self.catalog, source.table, columns) is None:
                raise PlanError(f'{metric.name} cannot be split or filtered by {name.lower()}: it describes {phrase(source.table)}, and one of them is not linked to one {name.lower()}.')
        groups = self.splits(source)
        where = [test(f, source.column(reach(self.catalog, source.table, f.columns))) for f in filters] + [self.related(source, r) for r in related] + between(started, window) + source.guards()
        if first and source.table in self.filtered:
            where.append(f"{source.column(f'{source.table}.{path[0][0][1]}')} IS NOT NULL")
        if self.plan.grain:
            groups.append((self.plan.grain, bucket(self.plan.grain, started)))
        value = 'COUNT(*)'
        if metric.kind == 'returning':
            where.append(f"{started} < '{shift(self.today.isoformat(), 'day', 1 - metric.days)}'")
            again = ' AND '.join([f"later.{quote(metric.column)} = {person}", *own, f"JULIANDAY(DATE(later.{quote(metric.date.split('.')[-1])})) - JULIANDAY(DATE({started})) BETWEEN 1 AND {metric.days}"])
            value = f'100.0 * SUM(EXISTS (SELECT 1 FROM {quote(metric.table)} AS later WHERE {again})) / COUNT(*)'
        text = source.sql()
        if first:
            text = text.replace(f'FROM {quote(source.table)}', f'FROM {first} LEFT JOIN {quote(source.table)} ON {field(f"{source.table}.{path[0][0][1]}")} = {person}', 1)
        return groups, value, text, where

    def links(self, table):
        from app.query_engine.contracts import links
        return links(self.catalog, table)

    @staticmethod
    def select(columns, source, where, group=0):
        text = f"SELECT {', '.join(f'{e} AS {quote(a)}' for a, e in columns)} {source if isinstance(source, str) else source.sql()}"
        return text + (f" WHERE {' AND '.join(where)}" if where else '') + (f" GROUP BY {', '.join(str(i + 1) for i in range(group))}" if group else '')

    # ---------------------------------------------------------------- the whole question

    def value(self, name, slots, period, whole):
        """An expression for a metric, made from the columns of its parts."""
        metric = self.known[name]
        if metric.kind not in ('ratio', 'difference'):
            return slots(name, period, whole)
        if metric.kind == 'difference':
            a, b = self.value(metric.of, slots, period, whole), self.value(metric.minus, slots, period, whole)
            return f'CASE WHEN {a} IS NULL AND {b} IS NULL THEN NULL ELSE COALESCE({a}, 0) - COALESCE({b}, 0) END'
        a = self.value(metric.of, slots, period, whole)
        b = self.value(metric.by, slots, 'always' if metric.by_all_dates else period, whole)
        return f"{'100.0' if metric.unit == 'percent' else '1.0'} * COALESCE({a}, 0) / NULLIF({b}, 0)"

    def sql(self):
        plan = self.plan
        if plan.compare and plan.grain:
            raise PlanError('Compare two periods, or show one split by time, but not both at once.')
        window = plan.window
        if plan.show == 'growth' and window and window.start and plan.grain in STEP:
            unit, count = STEP[plan.grain]  # The first period shown needs the one before it.
            window = window.model_copy(update={'start': shift(window.start, unit, -count)})
        periods = {'now': window, 'before': plan.compare, 'always': None}
        wanted = {}

        def slots(name, period, whole):
            whole = whole and plan.show == 'share' and self.parted
            return quote(wanted.setdefault((name, period, whole), slug(name) + {'now': '', 'before': '_before', 'always': '_all_dates'}[period] + '_of_all' * whole))
        self.parted = any(f.part for f in [*plan.filters, *plan.related])
        columns = []
        for name in plan.metrics:
            columns.append((slug(name), self.value(name, slots, 'now', False)))
            if plan.compare:
                before = self.value(name, slots, 'before', False)
                if plan.compare_average:
                    if not add_up(self.known, name):
                        raise PlanError(f'{self.known[name].name} cannot be averaged over periods, because it is not a total.')
                    before = f'1.0 * ({before}) / {plan.compare_average}'
                columns.append((slug(name) + '_before', before))
        if plan.show == 'share' and self.parted:
            columns.append((slug(plan.metrics[0]) + '_of_all', self.value(plan.metrics[0], slots, 'now', True)))
        pieces = [self.measure(name, periods[period], whole) for name, period, whole in wanted]
        groups = [a for a, _ in pieces[0][0]]
        names = list(wanted.values())
        simple = len(pieces) == 1 and len(columns) == 1 and self.known[plan.metrics[0]].kind not in ('ratio', 'difference')
        if simple:
            g, value, source, where = pieces[0]
            steps, body = [], self.select([*g, (columns[0][0], value)], source, where, len(g))
        else:
            union = [self.select([*g, *[(n, value if n == name else 'NULL') for n in names]], source, where, len(g)) for name, (g, value, source, where) in zip(names, pieces)]
            lined = f"SELECT {', '.join([*map(quote, groups), *[f'MAX({quote(n)}) AS {quote(n)}' for n in names]])} FROM parts" + (f" GROUP BY {', '.join(map(quote, groups))}" if groups else '')
            steps = [('parts', ' UNION ALL '.join(union)), ('grouped', lined)]
            body = f"SELECT {', '.join([*map(quote, groups), *[f'{e} AS {quote(a)}' for a, e in columns]])} FROM grouped"
        return self.finish(steps, body, groups, simple)

    def without_any(self):
        """For "bottom 3" and "lowest": a query for how many things have no rows at all, and so no rank."""
        plan = self.plan
        if not plan.rank or plan.rank.descending or plan.rank.by != 'value' or plan.grain or len(plan.splits) != 1 or plan.show != 'value':
            return None
        table = plan.splits[0].columns[0].split('.')[0]
        if len(plan.splits[0].columns) != 1 or key(plan.splits[0].name) != key(table) or any(r.entity != table for r in plan.related):
            return None
        source = Source(self.catalog, table, self.filtered)
        where = source.guards() + [test(f, source.column(reach(self.catalog, table, f.columns))) for f in plan.filters if reach(self.catalog, table, f.columns)]
        where += [self.related(source, r) for r in plan.related]
        ranked = Compiler(plan.model_copy(update={'rank': None}), self.catalog, self.known, self.today, self.filtered).sql()
        return f"SELECT (SELECT COUNT(*) {source.sql()}{' WHERE ' + ' AND '.join(where) if where else ''}) - (SELECT COUNT(*) FROM ({ranked}) WHERE {quote(slug(plan.splits[0].name))} IS NOT NULL) AS missing"

    def finish(self, steps, body, groups, simple):
        plan = self.plan
        main = quote(slug(plan.metrics[0]))
        labels = [quote(g) for g in groups]
        extra, order, where = [], [], []
        values = [quote(slug(m)) for m in plan.metrics]
        ranks = {'value': main, 'change': quote('change'), 'percent': quote('change_percent')}
        if plan.compare:
            before = quote(slug(plan.metrics[0]) + '_before')
            # No sales is a total of zero. No orders is not an average of zero, so there is no change to work out.
            now = f'COALESCE({main}, 0)' if counts(self.known, plan.metrics[0]) else main
            extra = [('change', f'{now} - ' + (f'COALESCE({before}, 0)' if now != main else before)), ('change_percent', f'100.0 * ({now} - {before}) / NULLIF(ABS({before}), 0)')]
            values = [v for m in plan.metrics for v in (quote(slug(m)), quote(slug(m) + '_before'))]
        elif plan.show == 'growth':
            if not plan.grain or plan.grain == 'weekday':
                raise PlanError('Say which periods to compare, such as "by month" or "Q2 2026 vs Q1 2026".')
            part = f"PARTITION BY {', '.join(labels[:-1])} " if labels[:-1] else ''
            last = f'LAG({main}) OVER ({part}ORDER BY {labels[-1]})'
            number = position(plan.grain, labels[-1])
            # Only the period just before counts: a gap in the data is not "the month before".
            follows = f'{number} - LAG({number}) OVER ({part}ORDER BY {labels[-1]}) = 1'
            extra = [('change', f'CASE WHEN {follows} THEN {main} - {last} END'), ('change_percent', f'CASE WHEN {follows} THEN 100.0 * ({main} - {last}) / NULLIF(ABS({last}), 0) END')]
        elif plan.show == 'running':
            if not plan.grain or not add_up(self.known, plan.metrics[0]):
                raise PlanError('A running total needs a total and a period, such as revenue by month.')
            part = f"PARTITION BY {', '.join(labels[:-1])} " if labels[:-1] else ''
            extra = [('running_total', f'SUM({main}) OVER ({part}ORDER BY {labels[-1]})')]
        elif plan.show == 'share':
            whole = quote(slug(plan.metrics[0]) + '_of_all')
            if not self.parted and not add_up(self.known, plan.metrics[0]):
                raise PlanError(f'{self.known[plan.metrics[0]].name} does not add up to a whole, so it has no shares.')
            extra = [('share_percent', f'100.0 * COALESCE({main}, 0) / NULLIF({whole}, 0)' if self.parted else f'100.0 * {main} / NULLIF(SUM({main}) OVER (), 0)')]
            values += [whole] * self.parted
            ranks['value'] = quote('share_percent')
        if extra or plan.threshold or plan.rank and plan.rank.within or plan.show in ('mean', 'groups', 'top_share', 'group_share'):
            steps = [*steps, ('result', body)]
            if extra:
                steps.append(('compared', f"SELECT {', '.join([*labels, *values, *[f'{e} AS {quote(a)}' for a, e in extra]])} FROM result"))
            table = steps[-1][0]
            added = [quote(a) for a, _ in extra]
            lead = plan.show in ('share', 'running') or plan.percent_first
            shown = [*labels, *([added[-1], *values, *added[:-1]] if lead else [*values, *added])]
            if plan.show == 'growth' and plan.window and plan.window.start:
                first = f"'{plan.window.start}'"
                where.append(f'{labels[-1]} >= {bucket(plan.grain, first)}')
            if plan.show == 'growth':
                where.append('"change" IS NOT NULL')
            if plan.threshold:
                where.append(f"{ranks[plan.threshold.on]} {COMPARE[plan.threshold.operator]} {plan.threshold.value:g}" if plan.threshold.value != int(plan.threshold.value) else f'{ranks[plan.threshold.on]} {COMPARE[plan.threshold.operator]} {int(plan.threshold.value)}')
            if plan.show == 'mean':
                mean = f'AVG({main})'
                if plan.grain != 'weekday' and add_up(self.known, plan.metrics[0]):
                    # A day with no orders is a day with zero orders. Days before or after all data are not.
                    mean = f'1.0 * SUM({main}) / ({self.periods()})'
                shown = [*labels[:-1], f'{mean} AS {quote("average_" + slug(plan.metrics[0]))}']
                body = f"SELECT {', '.join(shown)} FROM {table}" + (f" GROUP BY {', '.join(labels[:-1])}" if labels[:-1] else '')
                return self.done(steps, body, '')
            if plan.show == 'groups':
                name = slug(plan.splits[0].name)
                return self.done(steps, f"SELECT COUNT(*) AS {quote(name if name.endswith('s') else name + 's')} FROM {table}" + (f" WHERE {' AND '.join(where)}" if where else ''), '')
            if plan.show == 'group_share':
                name = slug(plan.splits[0].name)
                over = f"(SELECT COUNT(*) FROM {table} WHERE {' AND '.join([*where, f'{labels[0]} IS NOT NULL'])})"
                everyone = self.everyone()
                return self.done(steps, f'SELECT 100.0 * {over} / NULLIF({everyone}, 0) AS "share_percent", {over} AS {quote(name + "s")}, {everyone} AS {quote(name + "s_of_all")}', '')
            if plan.show == 'top_share':
                top = f'SELECT {main} FROM {table} WHERE {labels[0]} IS NOT NULL ORDER BY {main} DESC LIMIT {plan.rank.limit}'
                return self.done(steps, f'SELECT 100.0 * (SELECT SUM({main}) FROM ({top})) / NULLIF(SUM({main}), 0) AS "share_percent", (SELECT SUM({main}) FROM ({top})) AS {main}, SUM({main}) AS {quote(slug(plan.metrics[0]) + "_of_all")} FROM {table}', '')
            body = f"SELECT {', '.join(shown)} FROM {table}"
        else:
            shown = None
        rank = plan.rank
        if rank:
            by = ranks[rank.by]
            if by not in (main, quote('share_percent')) and not extra:
                raise PlanError('Say which periods to compare.')
            way = 'DESC' if rank.descending else 'ASC'
            if groups and rank.limit:
                where.append(f'{labels[0]} IS NOT NULL')
            if rank.within:
                inside = quote(slug(rank.within))
                steps.append(('ranked', f"SELECT *, ROW_NUMBER() OVER (PARTITION BY {inside} ORDER BY {by} {way}) AS place FROM {steps[-1][0]}" + (f" WHERE {' AND '.join(where)}" if where else '')))
                return self.done(steps, f"SELECT {', '.join(shown)} FROM ranked WHERE place <= {rank.limit}", f' ORDER BY {inside}, place')
            where.append(f'{by} IS NOT NULL')
            order = [f'{by} {way}', *labels]
        elif plan.grain:
            order = [quote(plan.grain), *[g for g in labels if g != quote(plan.grain)]]
        elif groups:
            order = [f"{quote('change') if plan.compare else main} DESC", *labels]
        if where and not shown:
            steps, body = [*steps, ('result', body)], f"SELECT * FROM result"
            where_text = ' WHERE ' + ' AND '.join(where)
        else:
            where_text = f" WHERE {' AND '.join(where)}" if where else ''
        tail = (f" ORDER BY {', '.join(order)}" if order else '') + (f' LIMIT {rank.limit}' if rank and rank.limit else '')
        return self.done(steps, body + where_text, tail)

    def everyone(self):
        """How many people or things a share of them is out of: all that the conditions on them leave, whether or not they have the measure."""
        plan, metric = self.plan, self.known[self.plan.metrics[0]]
        if len(plan.splits) != 1 or plan.grain:
            raise PlanError('I can work out one such share at a time, not one for each group. Ask about one group, or leave the split out.')
        if not plan.threshold or plan.threshold.operator in ('lt', 'lte', 'eq') and metric.kind != 'elapsed':
            raise PlanError('A share of these cannot be worked out: those with nothing at all would be missing from it.')
        table = plan.splits[0].columns[0].split('.')[0]
        source = Source(self.catalog, table, self.filtered)
        where = [test(f, source.column(place)) for f in plan.filters if (place := reach(self.catalog, table, f.columns))]
        where += [self.related(source, r) for r in plan.related]
        if metric.kind == 'elapsed' and metric.first and date_place(metric).split('.')[0] == table:
            where += between(source.column(date_place(metric)), plan.window)
        where += source.guards()
        return f"(SELECT COUNT(*) {source.sql()}{' WHERE ' + ' AND '.join(where) if where else ''})"

    def periods(self):
        """SQL for how many days, weeks or months the question covers, within the dates that have data."""
        ends = []
        for place in dict.fromkeys(self.dates):
            table, column = place.split('.', 1)
            stamp = f'SUBSTR({quote(column)}, 1, 10)'
            ends.append((f'(SELECT MIN({stamp}) FROM {quote(table)})', f'(SELECT MAX({stamp}) FROM {quote(table)})'))
        first, last = (e[0] if len(e) == 1 else f"{f}({', '.join(e)})" for f, e in (('MIN', [a for a, _ in ends]), ('MAX', [b for _, b in ends])))
        window, grain = self.plan.window, self.plan.grain
        if window and window.start:
            first = f"MAX({first}, '{window.start}')"
        if window and window.end:
            last = f"MIN({last}, '{shift(window.end, 'day', -1)}')"
        return f'{position(grain, bucket(grain, last))} - {position(grain, bucket(grain, first))} + 1'

    @staticmethod
    def done(steps, body, tail):
        return (f"WITH {', '.join(f'{n} AS ({s})' for n, s in steps)} " if steps else '') + body + tail


def as_filter(rule):
    from app.schemas.analysis import Filter
    return Filter(name=rule.column, columns=[f'{rule.table}.{rule.column}'], operator='in' if rule.keep == 'only' else 'not_in', values=rule.values)


def compile_analysis(analysis, catalog, definitions, today, filtered=()):
    """(sql, definitions used, date columns read). Raises PlanError when the data cannot answer."""
    try:
        compiler = Compiler(analysis, catalog, definitions, today, filtered)
        sql = compiler.sql()
    except PlanError:
        raise
    except DefinitionError as exc:
        raise PlanError(str(exc)) from exc
    return sql, compiler.used, list(dict.fromkeys(compiler.dates))
