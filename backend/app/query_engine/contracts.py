"""Metric definitions: checking them against the database, and finding how to reach a column.

Definitions are saved with the workspace's words and descriptions (see context.py). Nothing here
or elsewhere guesses one: a business word without a definition is asked about.
"""
from collections import deque
import re

from app.query_engine.naming import singular, words
from app.schemas.analysis import Metric

BASE = ('count', 'sum', 'average', 'median', 'max', 'min', 'count_distinct', 'repeat', 'returning', 'first', 'elapsed')


class DefinitionError(ValueError):
    pass


def key(text):
    return tuple(singular(w) for w in words(text.casefold()))


def links(catalog, table):
    """Foreign keys of a table that lead to exactly one row: (column pairs, parent)."""
    info = catalog.tables[table]
    groups = {}
    for k in info.foreign_keys:
        groups.setdefault(k.constraint_id, []).append(k)
    found = []
    for keys in groups.values():
        parent = keys[0].target_table
        if parent not in catalog.tables:
            continue
        primary = [c.name for c in sorted(catalog.tables[parent].columns, key=lambda c: c.primary_key_position) if c.primary_key]
        keys = sorted(keys, key=lambda k: k.sequence)
        pairs = [(k.column, k.target_column or (primary[i] if i < len(primary) else None)) for i, k in enumerate(keys)]
        if all(b for _, b in pairs) and {b for _, b in pairs} == set(primary):
            found.append((pairs, parent))
    return found


def route(catalog, start, target):
    """The joins from a table up to one it belongs to: [(child, pairs, parent)]. None if there is none.

    Only child-to-parent links are followed, so a join can never repeat a row and inflate a total.
    Two equally short ways (a billing and a shipping customer) are a choice, not a default.
    """
    if start == target:
        return []
    queue, best, length = deque([(start, [])]), [], None
    while queue:
        table, path = queue.popleft()
        if length is not None and len(path) >= length:
            break
        for pairs, parent in links(catalog, table):
            if parent == start or any(parent == p for _, _, p in path):
                continue
            step = [*path, (table, pairs, parent)]
            if parent == target:
                best.append(step)
                length = len(step)
            else:
                queue.append((parent, step))
    if len(best) > 1:
        raise DefinitionError(f'{start} is linked to {target} in more than one way. Say which link is meant.')
    return best[0] if best else None


def reach(catalog, table, places):
    """The one of these table.column places that rows of the table lead to, or None."""
    found = []
    for place in places:
        owner = place.split('.')[0]
        if owner in catalog.tables and (path := route(catalog, table, owner)) is not None:
            found.append((len(path), place))
    found.sort()
    if len(found) > 1 and found[0][0] == found[1][0] and found[0][1] != found[1][1] and found[0][0] > 0:
        raise DefinitionError(f'{found[0][1]} and {found[1][1]} both fit. Say which is meant.')
    return found[0][1] if found else None


def counted_table(metric):
    """For the time to a first or later row: the table of the people or things that wait."""
    table = date_place(metric).split('.')[0]
    return metric.start if table == metric.table else table


def date_place(metric):
    return metric.date if metric.date is None or '.' in metric.date else f'{metric.table}.{metric.date}'


class Definitions:
    """The definitions in force, plus the measures one question made for itself."""
    def __init__(self, metrics=(), dimensions=(), segments=(), local=()):
        self.metrics = {m.id: m for m in metrics}
        self.dimensions = list(dimensions)
        self.segments = list(segments)
        self.local = {m.id: m for m in local if m.id not in self.metrics}

    def __getitem__(self, name):
        found = self.metrics.get(name) or self.local.get(name)
        if found is None:
            raise DefinitionError(f'There is no metric called {name}.')
        return found

    def parts(self, name, trail=()):
        """The stored measures a metric is made from."""
        metric = self[name]
        if name in trail:
            raise DefinitionError(f'{metric.name} is defined through itself.')
        if metric.kind in BASE:
            return [name]
        found = []
        for other in (metric.of, metric.by if metric.kind == 'ratio' else metric.minus):
            found += [p for p in self.parts(other, (*trail, name)) if p not in found]
        return found

    def same_as(self, metric):
        """A saved definition of exactly this measure, so an answer can show it."""
        fields = ('kind', 'table', 'column', 'only', 'days', 'start', 'first', 'pick', 'since', 'summary', *(['date'] if metric.kind == 'elapsed' else []))
        return next((m for m in self.metrics.values() if not m.only and m.default_days is None and all(getattr(m, f) == getattr(metric, f) for f in fields)), metric)


def numeric(column):
    return any(t in column.data_type.casefold() for t in ('int', 'real', 'num', 'dec', 'double', 'float', 'money'))


def check_metric(metric, catalog, local=False):
    """Every table, column, value holder and join a definition needs has to exist."""
    def column(place, what):
        table, name = place.split('.') if '.' in place else (metric.table, place)
        info = catalog.tables.get(table)
        found = next((c for c in info.columns if c.name == name), None) if info else None
        if found is None:
            raise DefinitionError(f'{metric.name}: there is no column {table}.{name} for {what}.')
        if table != metric.table and route(catalog, metric.table, table) is None:
            raise DefinitionError(f'{metric.name}: rows of {metric.table} do not lead to one row of {table}, so {table}.{name} cannot be used.')
        return found
    if metric.kind not in BASE:
        return
    if metric.table not in catalog.tables:
        raise DefinitionError(f'{metric.name}: there is no table named {metric.table}.')
    if metric.column is not None:
        found = column(metric.column, 'the measure')
        if metric.kind in ('sum', 'average', 'median') and not numeric(found):
            raise DefinitionError(f'{metric.name}: {metric.table}.{metric.column} does not hold numbers.')
    if metric.date is not None:
        column(metric.date, 'the date')
    for rule in metric.only:
        column(f'{rule.table}.{rule.column}', 'a condition')
        if (metric.kind in ('returning', 'first') or metric.first) and rule.table != metric.table:
            raise DefinitionError(f'{metric.name}: conditions here have to be on {metric.table}.')
    if metric.kind == 'elapsed' and metric.first:
        start, own = counted_table(metric), date_place(metric).split('.')[0] == metric.table
        path = route(catalog, metric.table, start) if start in catalog.tables else None
        if metric.since and own:
            raise DefinitionError(f'{metric.name}: "since" needs a starting date held by the people or things themselves.')
        if own and metric.pick == 'first' or not own and metric.pick == 'next':
            raise DefinitionError(f'{metric.name}: "{metric.pick}" does not fit a wait that starts from {date_place(metric)}.')
        if not path or len(path[-1][1]) != 1:
            raise DefinitionError(f'{metric.name}: the first of {metric.table} needs a date of something those rows belong to.')
    if metric.kind == 'returning' and metric.start != 'first':
        table, _, name = metric.start.partition('.')
        if table not in catalog.tables or name not in {c.name for c in catalog.tables[table].columns}:
            raise DefinitionError(f'{metric.name}: there is no column {metric.start} to start from.')
        if (path := route(catalog, metric.table, table)) is None or len(path) != 1 or path[0][1][0][0] != metric.column:
            raise DefinitionError(f'{metric.name}: {metric.table}.{metric.column} has to be the link to {table}.')


def check_definitions(metrics, dimensions, segments, catalog, has_value, taken):
    """Refuse a set of definitions that is wrong for this database or contradicts itself."""
    seen = {}

    def claim(phrase, owner):
        k = key(phrase)
        if not k:
            raise DefinitionError(f'"{phrase}" needs at least one letter or number.')
        if k in taken:
            raise DefinitionError(f'"{phrase}" is already one of your words, for {taken[k]}. Keep one meaning.')
        if seen.setdefault(k, owner) != owner:
            raise DefinitionError(f'"{phrase}" is defined twice, for {seen[k]} and {owner}. Each phrase can mean one thing.')
    ids = [m.id for m in metrics]
    for metric in metrics:
        if not re.fullmatch(r'[a-z][a-z0-9_]{0,59}', metric.id):
            raise DefinitionError(f'{metric.name}: use a short id of lowercase letters, digits and underscores.')
        if ids.count(metric.id) > 1:
            raise DefinitionError(f'The id {metric.id} is used twice.')
        for phrase in (metric.name, *metric.also_called):
            claim(phrase, metric.name)
        for other in filter(None, (metric.of, metric.by, metric.minus, metric.detail)):
            if other not in ids:
                raise DefinitionError(f'{metric.name} refers to {other}, which is not defined.')
        check_metric(metric, catalog)
        for rule in metric.only:
            for value in rule.values:
                if value is not None and not has_value(rule.table, rule.column, value):
                    raise DefinitionError(f'{metric.name}: {rule.table}.{rule.column} has no value "{value}". Values must match the data exactly.')
    known = Definitions(metrics)
    for metric in metrics:
        known.parts(metric.id)
        if metric.detail and known[metric.detail].kind != metric.kind:
            raise DefinitionError(f'{metric.name}: its detail metric has to be the same kind.')
    for dimension in dimensions:
        for phrase in (dimension.name, *dimension.also_called):
            claim(phrase, dimension.name)
        for place in dimension.columns:
            table, _, column = place.partition('.')
            if table not in catalog.tables or column not in {c.name for c in catalog.tables[table].columns}:
                raise DefinitionError(f'{dimension.name}: there is no column {place}.')
    by_name = {d.name: d for d in dimensions}
    for segment in segments:
        for phrase in (segment.name, *segment.also_called):
            claim(phrase, segment.name)
        if segment.dimension not in by_name:
            raise DefinitionError(f'{segment.name} refers to {segment.dimension}, which is not a defined dimension.')
        for value in segment.values:
            if not any(has_value(*place.split('.', 1), value) for place in by_name[segment.dimension].columns):
                raise DefinitionError(f'{segment.name}: {segment.dimension} has no value "{value}".')


__all__ = ['counted_table', 'Definitions', 'DefinitionError', 'Metric', 'check_definitions', 'check_metric', 'date_place', 'key', 'links', 'numeric', 'reach', 'route']
