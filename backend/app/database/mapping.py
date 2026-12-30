"""Present a workspace's own tables under the names the dashboards calculate with.

The dashboards' SQL reads fixed names such as users.signup_date. A mapping creates
temporary, connection-local views with those names, so formulas stay identical for
every database and the file itself is never written to.
"""
from dataclasses import dataclass, replace
import re
import sqlite3

import sqlglot
from sqlglot import exp

from app.database.adapter import ColumnInfo, TableInfo
from app.database.sqlite import SQLiteAdapter
from app.schemas.context import TableMapping
from app.query_engine.naming import is_date_name, is_identifier, tokens


class MappingError(ValueError):
    pass


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str = 'text'  # text, id, date or number
    required: bool = True
    used_for: str = ''
    hints: tuple[str, ...] = ()


@dataclass(frozen=True)
class Role:
    name: str
    label: str
    used_for: str
    table_hints: tuple[str, ...]
    fields: tuple[Field, ...]


PEOPLE = ('user', 'customer', 'client', 'member', 'subscriber', 'account', 'person', 'contact')
PERSON = Field('user_id', 'User ID', 'id', hints=PEOPLE)
ROLES = (
    Role('users', 'Users', 'Overview, retention, investigations', PEOPLE, (
        PERSON,
        Field('signup_date', 'Signup date', 'date', False, 'new users, retention', ('signup', 'sign', 'registered', 'registration', 'joined', 'created', 'creation')),
        Field('acquisition_channel', 'Acquisition channel', 'text', False, 'channel revenue, breakdowns', ('channel', 'source')),
        Field('country', 'Country', 'text', False, 'breakdowns', ('country',)),
        Field('device_type', 'Device', 'text', False, 'breakdowns', ('device', 'platform')))),
    Role('events', 'Activity events', 'Active users, retention, funnels, experiments, investigations', ('event', 'activity', 'action', 'interaction'), (
        PERSON,
        Field('event_timestamp', 'When it happened', 'date', hints=('event', 'occurred', 'happened', 'timestamp', 'time', 'created', 'date')),
        Field('event_type', 'Event name', 'text', False, 'funnels, experiments, conversion', ('type', 'name', 'action', 'event')))),
    Role('sessions', 'Sessions', 'Sessions per user and session length', ('session', 'visit'), (
        Field('session_id', 'Session ID', 'id', hints=('session', 'visit')), PERSON,
        Field('session_start', 'Start time', 'date', hints=('start', 'started', 'begin', 'began')),
        Field('session_end', 'End time', 'date', False, 'session length', ('end', 'ended', 'finished')))),
    Role('orders', 'Orders', 'Revenue on Overview and Investigations', ('order', 'purchase', 'sale', 'transaction', 'payment', 'invoice'), (
        PERSON,
        Field('order_timestamp', 'Order date', 'date', hints=('order', 'ordered', 'purchased', 'purchase', 'sold', 'paid', 'created', 'date')),
        Field('revenue', 'Amount', 'number', hints=('revenue', 'amount', 'total', 'price')))),
    Role('experiments', 'Experiments', 'Experimentation Lab', ('experiment',), (
        Field('experiment_id', 'Experiment ID', 'id', hints=('experiment',)),
        Field('experiment_name', 'Experiment name', 'text', hints=('name', 'title')))),
    Role('experiment_assignments', 'Experiment assignments', 'Experimentation Lab', ('assignment', 'exposure', 'enrollment'), (
        Field('experiment_id', 'Experiment ID', 'id', hints=('experiment',)), PERSON,
        Field('variant', 'Group (control or treatment)', 'text', hints=('variant', 'group', 'arm')),
        Field('assigned_at', 'Assigned at', 'date', hints=('assigned', 'assignment', 'exposed', 'enrolled', 'created')))),
)
BY_NAME = {role.name: role for role in ROLES}
# Stored numbers that count from 1970 are read as dates; everything else must already be ISO.
FORMATS = {'iso': '{0}', 'unix': "datetime({0},'unixepoch')", 'unix_ms': "datetime({0}/1000,'unixepoch')"}


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def condition(filters):
    """SQL that is true for the rows to use. Empty cells are matched only when asked for."""
    parts = []
    for item in filters:
        column = quoted(item.column)
        listed = ', '.join("'" + v.replace("'", "''") + "'" for v in item.values if v is not None)
        chosen = f'COALESCE(CAST({column} AS TEXT) IN ({listed}), 0)' if listed else '0'
        if None in item.values:
            chosen = f'({chosen} OR {column} IS NULL)'
        parts.append(chosen if item.keep == 'only' else f'NOT {chosen}')
    return ' AND '.join(parts)


def filter_notes(mappings):
    """What the dashboards leave out, in words, to show beside their numbers."""
    notes = []
    for mapping in mappings:
        for item in mapping.filters:
            values = ', '.join('(empty)' if v is None else v for v in item.values)
            notes.append(f"{BY_NAME[mapping.role].label}: {'only' if item.keep == 'only' else 'leaving out'} {item.column} = {values}")
    return notes


LINKED = ('events', 'sessions', 'orders', 'experiment_assignments')


class MappedAdapter(SQLiteAdapter):
    def __init__(self, path, mappings) -> None:
        super().__init__(path)
        self.mappings = {m.role: m for m in mappings}
        self._physical = {t.name: t for t in SQLiteAdapter(path).discover_schema()}
        users = self.mappings.get('users')
        self._left_out = None
        if users and users.filters:
            # Leaving out a person (a test account, say) leaves out everything they did.
            # IDs missing from the users table altogether are not affected.
            person, source, kept = quoted(users.columns['user_id']), f'main.{quoted(users.table)}', condition(users.filters)
            self._left_out = f'(SELECT {person} FROM {source} WHERE {person} IS NOT NULL AND NOT ({kept}) AND {person} NOT IN (SELECT {person} FROM {source} WHERE {person} IS NOT NULL AND {kept}))'
            for role in LINKED:
                table = self._physical.get(role)
                if role not in self.mappings and table and any(c.name == 'user_id' for c in table.columns):
                    self.mappings[role] = TableMapping(role=role, table=role, columns={'user_id': 'user_id'})

        self.warnings = []
        self._until = {}
        self._ignore_future()

    def _ignore_future(self):
        """A mistyped year such as 2099 would become "today" for every dashboard."""
        for role, (column, noun) in {'users': ('signup_date', 'signup dates'), 'events': ('event_timestamp', 'activity events'), 'sessions': ('session_start', 'sessions'), 'orders': ('order_timestamp', 'orders')}.items():
            mapping = self.mappings.get(role) or (TableMapping(role=role, table=role, columns={}) if role in self._physical else None)
            stored = {c.name for c in self._physical[mapping.table].columns} if mapping else set()
            source = mapping and (mapping.columns.get(column) or (column if column in stored else None))
            if not source:
                continue
            stamp = f"DATE({FORMATS[mapping.formats.get(column, 'iso')].format(quoted(source))})"
            count = SQLiteAdapter(self.path).execute_readonly(f"SELECT SUM({stamp} > DATE('now','+1 day')) AS late, COUNT({stamp}) AS n FROM {quoted(mapping.table)}", 1, 8)[1][0]
            # Data that is entirely in the future is a plan or a test set, not a typing mistake.
            if not count['late'] or count['late'] == count['n']:
                continue
            columns = {**mapping.columns, column: source}
            if 'user_id' in stored:
                columns.setdefault('user_id', 'user_id')
            self.mappings[role] = mapping.model_copy(update={'columns': columns})
            self._until[role] = f"({stamp} IS NULL OR {stamp} <= DATE('now','+1 day'))"
            self.warnings.append(f"{count['late']:,} future date{'' if count['late'] == 1 else 's'} in {mapping.table}.{source} ignored.")

    def scope(self, sql):
        """Apply the saved row filters to a question's own SQL, so it matches the dashboards.

        The filtered tables are written out as WITH clauses, so the SQL shown is the SQL run.
        A filter on a column the question itself mentions is left to the question.
        """
        tree = sqlglot.parse_one(sql, read='sqlite')
        named = {c.name.casefold() for c in tree.find_all(exp.Column)}
        used = {t.name for t in tree.find_all(exp.Table)}
        clauses, notes, skipped = {}, [], []
        shared = [m.table for m in self.mappings.values()]
        for role, mapping in self.mappings.items():
            if mapping.table not in used:
                continue
            kept = [f for f in mapping.filters if f.column.casefold() not in named]
            skipped += [f'{mapping.table}.{f.column}' for f in mapping.filters if f not in kept]
            people = self.mappings.get('users')
            person_free = self._left_out and role in LINKED and not {f.column.casefold() for f in people.filters} & named
            if self._left_out and role in LINKED and not person_free:
                skipped += [f'{people.table}.{f.column}' for f in people.filters if f.column.casefold() in named]
            where = self._where(mapping.model_copy(update={'filters': kept}), person_free, False)
            if not where:
                continue
            if shared.count(mapping.table) > 1:
                skipped.append(mapping.table)
                continue
            clauses[mapping.table] = f'{quoted(mapping.table)} AS (SELECT * FROM main.{quoted(mapping.table)}{where})'
            notes += filter_notes([mapping.model_copy(update={'filters': kept})])
            if person_free:
                notes += filter_notes([people])
        if clauses:
            sql = 'WITH ' + ', '.join(clauses.values()) + (', ' + sql[5:] if sql.startswith('WITH ') else ' ' + sql)
        return sql, list(dict.fromkeys(notes)), list(dict.fromkeys(skipped))

    def _where(self, mapping, people=True, dates=True):
        parts = [condition(mapping.filters)] if mapping.filters else []
        if dates and mapping.role in self._until and mapping.role != 'users':
            parts.append(self._until[mapping.role])
        if people and self._left_out and mapping.role in LINKED:
            person = quoted(mapping.columns['user_id'])
            parts.append(f'({person} IS NULL OR {person} NOT IN {self._left_out})')
        return f" WHERE {' AND '.join(parts)}" if parts else ''

    def _value(self, mapping, name, column):
        value = FORMATS[mapping.formats.get(name, 'iso')].format(quoted(column))
        if mapping.role == 'users' and name == 'signup_date' and 'users' in self._until:
            return f"CASE WHEN {self._until['users']} THEN {value} END"  # The person stays; the date does not.
        return value

    def _columns(self, mapping):
        """(name shown to the dashboards, stored column) for one mapped table."""
        table = self._physical[mapping.table]
        stored = {c.name: c for c in table.columns}
        mapped = [(name, stored[column]) for name, column in mapping.columns.items()]
        taken = {name.casefold() for name in mapping.columns}
        # Other columns stay visible under their own names, as with an unmapped table.
        return mapped + [(c.name, c) for c in table.columns if c.name.casefold() not in taken]

    def _connect(self) -> sqlite3.Connection:
        connection = super()._connect()
        try:
            connection.execute('PRAGMA temp_store = MEMORY')
            connection.execute('PRAGMA query_only = OFF')  # The file itself is opened read-only.
            for mapping in self.mappings.values():
                parts = [f"{self._value(mapping, name, column.name)} AS {quoted(name)}" for name, column in self._columns(mapping)]
                connection.execute(f"CREATE TEMP VIEW {quoted(mapping.role)} AS SELECT {', '.join(parts)} FROM main.{quoted(mapping.table)}{self._where(mapping)}")
            connection.execute('PRAGMA query_only = ON')
        except Exception:
            connection.close()
            raise
        return connection

    def discover_schema(self) -> tuple[TableInfo, ...]:
        views = [TableInfo(m.role, tuple(replace(column, name=name) for name, column in self._columns(m))) for m in self.mappings.values()]
        return (*[t for t in self._physical.values() if t.name.casefold() not in {name.casefold() for name in self.mappings}], *views)


def check_mappings(mappings, adapter):
    """Reject a mapping that would produce wrong numbers, and note how its dates are stored."""
    physical = {t.name: {c.name for c in t.columns} for t in adapter.discover_schema()}
    checked = []
    for mapping in mappings:
        role = BY_NAME.get(mapping.role)
        if role is None:
            raise MappingError(f'{mapping.role} is not something the dashboards use.')
        if any(m.role == mapping.role for m in checked):
            raise MappingError(f'{role.label} is mapped twice. Choose one table.')
        if mapping.table not in physical:
            raise MappingError(f'There is no table named {mapping.table}.')
        fields = {f.name: f for f in role.fields}
        for name, column in mapping.columns.items():
            if name not in fields:
                raise MappingError(f'{role.label} has no field named {name}.')
            if column not in physical[mapping.table]:
                raise MappingError(f'{mapping.table} has no column named {column}.')
        absent = [f.label for f in role.fields if f.required and f.name not in mapping.columns]
        if absent:
            raise MappingError(f'{role.label}: choose a column for {", ".join(absent)}.')
        for item in mapping.filters:
            if item.column not in physical[mapping.table]:
                raise MappingError(f'{mapping.table} has no column named {item.column}.')
        if len({item.column for item in mapping.filters}) < len(mapping.filters):
            raise MappingError(f'{role.label}: use each column in one filter only.')
        kept = f' AND {condition(mapping.filters)}' if mapping.filters else ''
        if kept and not adapter.execute_readonly(f'SELECT 1 FROM {quoted(mapping.table)} WHERE 1{kept} LIMIT 1', 1, 8)[1]:
            raise MappingError(f'{role.label}: these filters leave no rows in {mapping.table}.')
        formats = {}
        for name, column in mapping.columns.items():
            kind = fields[name].kind
            if kind not in ('date', 'number'):
                continue
            source = f'{quoted(column)} AS value FROM {quoted(mapping.table)} WHERE {quoted(column)} IS NOT NULL{kept} LIMIT 1000'
            rows = adapter.execute_readonly(f'SELECT typeof({quoted(column)}) AS kind, DATE({quoted(column)}) IS NOT NULL AS dated, {source}', 1000, 5)[1]
            where = f'{mapping.table}.{column}'
            if kind == 'number' and any(r['kind'] not in ('integer', 'real') for r in rows):
                raise MappingError(f'{where} is not stored as a number, so it cannot be added up as {fields[name].label}.')
            if kind == 'date' and rows:
                formats[name] = date_format(rows, where)
        checked.append(mapping.model_copy(update={'formats': formats}))
    mapped = MappedAdapter(adapter.path, checked)
    available = {t.name: {c.name for c in t.columns} for t in mapped.discover_schema()}
    changed = {m.role: m for m in checked}

    def one(sql):
        return mapped.execute_readonly(sql, 1, 8)[1][0]

    if 'users' in changed:
        count = one('SELECT COUNT(user_id) AS n, COUNT(DISTINCT user_id) AS people FROM users')
        if count['n'] != count['people']:
            raise MappingError(f"{changed['users'].table}.{changed['users'].columns['user_id']} repeats: {count['n']:,} rows for {count['people']:,} people. The users table needs one row per person.")
    for role in LINKED:
        if not ({'users', role} & changed.keys()) or 'user_id' not in available.get(role, ()) or 'user_id' not in available.get('users', ()):
            continue
        match = one(f'SELECT COUNT(*) AS n, COUNT(u.user_id) AS known FROM (SELECT user_id FROM {role} WHERE user_id IS NOT NULL LIMIT 1000) f LEFT JOIN users u ON u.user_id=f.user_id')
        if match['n'] and not match['known']:
            raise MappingError(f'None of the first {match["n"]:,} user IDs in {BY_NAME[role].label.lower()} exist in the users table. Check that both use the same kind of ID.')
    return checked


def date_format(rows, where):
    values = [r['value'] for r in rows]
    if all(r['kind'] in ('integer', 'real') for r in rows):
        # Years 1980 to 2100, in seconds or milliseconds since 1970.
        if all(3.1e8 <= v <= 4.2e9 for v in values):
            return 'unix'
        if all(3.1e11 <= v <= 4.2e12 for v in values):
            return 'unix_ms'
    elif all(r['dated'] and re.match(r'\d{4}-\d{2}-\d{2}(?:$|[T ])', str(r['value'])) for r in rows):
        return 'iso'
    raise MappingError(f'{where} does not hold dates in a form Veyra can read, such as 2026-03-31. Example: {str(values[0])[:40]}')


def describe_roles(tables, mappings):
    """What each dashboard table is, whether it was found, and a guess for a person to confirm."""
    physical = {t.name: t for t in tables}
    mapped = {m.role: m for m in mappings}
    people = mapped['users'].table if 'users' in mapped else None
    found = []
    for role in ROLES:
        own = {c.name for c in physical[role.name].columns} if role.name in physical else set()
        complete = {f.name for f in role.fields if f.required} <= own
        guess = None
        if role.name not in mapped:
            guess = {'table': role.name, 'columns': {f.name: f.name for f in role.fields if f.name in own}} if complete else suggest(role, tables, people)
        if role.name == 'users' and people is None:
            people = role.name if complete else guess['table'] if guess else None
        found.append({'role': role.name, 'label': role.label, 'used_for': role.used_for,
            'status': 'mapped' if role.name in mapped else 'found' if complete else 'missing', 'suggestion': guess,
            'fields': [{'name': f.name, 'label': f.label, 'required': f.required, 'used_for': f.used_for} for f in role.fields]})
    return found


def suggest(role, tables, people):
    """Guess from names alone. Never applied: a person has to save it."""
    best = None
    for table in tables:
        name = tokens(table.name)
        rank = next((i for i, hint in enumerate(role.table_hints) if hint in name), None)
        if rank is None:
            continue
        columns = {}
        for field in role.fields:
            choice = suggest_column(role, field, table, people, set(columns.values()))
            if choice:
                columns[field.name] = choice
        missing = sum(f.required and f.name not in columns for f in role.fields)
        score = (missing, len(name), rank, table.name)
        if best is None or score < best[0]:
            best = (score, {'table': table.name, 'columns': columns})
    return best[1] if best else None


def suggest_column(role, field, table, people, used):
    free = [c for c in table.columns if c.name not in used]
    exact = next((c.name for c in free if c.name.casefold() == field.name), None)
    if exact:
        return exact
    if field.kind == 'id':
        own = field.name == 'user_id' and role.name == 'users' or role.name == 'sessions' and field.name == 'session_id' or role.name == 'experiments'
        if own:
            keys = [c.name for c in table.columns if c.primary_key]
            return keys[0] if len(keys) == 1 else None
        if field.name == 'user_id':
            linked = {k.column for k in table.foreign_keys if k.target_table == people}
            if len(linked) == 1:
                return linked.pop()
        # "cust_id" and a column called just "cust" both point at a person; "customer_name" does not.
        free = [c for c in free if is_identifier(c.name) or len(tokens(c.name)) == 1]
    elif field.kind == 'date':
        free = [c for c in free if is_date_name(c.name, ('date', 'timestamp', 'time')) or tokens(c.name) & {'start', 'started', 'end', 'ended'}]
    else:
        free = [c for c in free if not is_identifier(c.name) and not is_date_name(c.name)]
    for hint in field.hints:
        matches = [c.name for c in free if hint in tokens(c.name)]
        if len(matches) == 1:
            return matches[0]
    return free[0].name if field.kind == 'date' and field.required and len(free) == 1 else None
