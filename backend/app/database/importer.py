"""Turn CSV and Excel files into one SQLite database, one table per file or sheet.

Types, dates, keys and links are declared only when every stored value agrees. Anything
that could be read two ways (03/04/2025) stays text and is reported, not guessed.
"""
from contextlib import closing
import codecs
import csv
from datetime import date, datetime, time as clock
import io
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile

from app.database.registry import DatabaseRegistryError
from app.query_engine.naming import is_identifier, tokens

SPREADSHEETS = {'.csv', '.tsv', '.txt', '.xlsx', '.xlsm'}
MAX_FILES, MAX_COLUMNS, MAX_ROWS = 20, 300, 3_000_000
MAX_UNZIPPED = 600 * 1024 * 1024
EMPTY = {'', 'null', 'NULL', 'N/A', 'n/a', '#N/A', 'NaN', 'nan'}

INTEGER = re.compile(r'-?(?:0|[1-9]\d{0,17})')
REAL = re.compile(r'-?(?:0|[1-9]\d*)?(?:\.\d+)?(?:[eE][-+]?\d{1,2})?')
MONEY = re.compile(r'-?[$€£]? ?-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?')
SLASHED = re.compile(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?')


def _date(text, day_first):
    match = SLASHED.fullmatch(text)
    if not match:
        return None
    first, second, year = int(match[1]), int(match[2]), int(match[3])
    day, month = (first, second) if day_first else (second, first)
    try:
        if match[4]:
            return datetime(year, month, day, int(match[4]), int(match[5]), int(match[6] or 0)).isoformat()
        return date(year, month, day).isoformat()
    except ValueError:
        return None


KINDS = {
    'integer': lambda v: INTEGER.fullmatch(v),
    # A long run of digits is a reference number, and rounding it would change it.
    'real': lambda v: any(c.isdigit() for c in v) and not re.fullmatch(r'-?\d{16,}', v) and REAL.fullmatch(v) and float(v) not in (float('inf'), float('-inf')),
    'money': lambda v: not re.search(r'\d{16,}', v) and MONEY.fullmatch(v) and not re.match(r'-?0\d', v),
    'day_first': lambda v: _date(v, True),
    'month_first': lambda v: _date(v, False),
}


def snake(text, fallback):
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(text).strip())
    name = re.sub(r'\W+', '_', text, flags=re.UNICODE).strip('_').casefold()[:60]
    return (f'n_{name}' if name[:1].isdigit() else name) or fallback


def unique(name, taken):
    found, count = name, 2
    while found in taken:
        found, count = f'{name}_{count}', count + 1
    taken.add(found)
    return found


def decode(content):
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode('utf-16')
    try:
        return content.decode('utf-8-sig')
    except UnicodeDecodeError:
        return content.decode('cp1252', errors='replace')


def csv_rows(name, content):
    if b'\x00' in content[:4096] and not content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raise DatabaseRegistryError(f'{name} is not a text file. Export it again as CSV.')
    text = decode(content)
    header = next((line for line in text.splitlines()[:50] if line.strip()), '')
    # The separator is the one that splits the header most; quoted text does not count.
    bare = re.sub(r'"[^"]*"', '', header)
    separator = max(',;\t|', key=bare.count)
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=separator)
    try:
        yield from reader
    except csv.Error as exc:
        raise DatabaseRegistryError(f'{name} could not be read near line {reader.line_num}: {exc}.') from exc


def cell(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == clock() else value.isoformat(timespec='seconds')
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return str(value)


def sheets(name, content):
    """(sheet name, rows) for each sheet with data."""
    import openpyxl
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNZIPPED:
                raise DatabaseRegistryError(f'{name} is too large once unpacked. Split it, or export it as CSV.')
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
    except DatabaseRegistryError:
        raise
    except Exception as exc:
        raise DatabaseRegistryError(f'{name} is not a readable Excel workbook. Save it again as .xlsx, or export it as CSV.') from exc
    for sheet in book.worksheets:
        sheet.reset_dimensions()  # The stored size is often wrong.
        yield sheet.title, ([cell(v) for v in row] for row in sheet.iter_rows(values_only=True))


def load(db, name, label, rows, taken, notes):
    """Store one table as text, then rewrite it with the types its values agree on."""
    rows = iter(rows)
    header = next((row for row in rows if any(str(c).strip() for c in row)), None)
    if header is None:
        return None
    while header and not str(header[-1]).strip():
        header = header[:-1]
    if len(header) > MAX_COLUMNS:
        raise DatabaseRegistryError(f'{label} has {len(header)} columns. The limit is {MAX_COLUMNS}.')
    if all(re.fullmatch(r'\s*-?[\d.,/:-]*\s*', str(c)) for c in header):
        raise DatabaseRegistryError(f'The first row of {label} should be column names, but it holds only numbers or dates.')
    seen = set()
    columns = [unique(snake(c, f'column_{i}'), seen) for i, c in enumerate(header, 1)]
    width = len(columns)
    possible = [dict(KINDS) for _ in columns]
    filled = [0] * width
    total = 0

    def cleaned():
        nonlocal total
        for number, row in enumerate(rows, 2):
            values = [str(v).strip() for v in row]
            if not any(values):
                continue
            if any(values[width:]):
                raise DatabaseRegistryError(f'Row {number} of {label} has more cells than there are column names. Check for unquoted separators.')
            values = [None if v in EMPTY else v for v in values[:width]] + [None] * (width - len(values))
            for i, value in enumerate(values):
                if value is None:
                    continue
                filled[i] += 1
                if possible[i]:
                    for kind in [k for k, fits in possible[i].items() if not fits(value)]:
                        del possible[i][kind]
            total += 1
            if total > MAX_ROWS:
                raise DatabaseRegistryError(f'{label} has more than {MAX_ROWS:,} rows. Import a shorter period, or upload a SQLite database.')
            yield values

    table = unique(snake(name, 'table'), taken)
    q = lambda n: '"' + n.replace('"', '""') + '"'
    db.execute('DROP TABLE IF EXISTS temp.raw')
    db.execute(f"CREATE TEMP TABLE raw ({', '.join(q(c) + ' TEXT' for c in columns)})")
    db.executemany(f"INSERT INTO raw VALUES ({', '.join('?' * width)})", cleaned())
    if not total:
        notes.append(f'{label} has column names but no rows, so it was skipped.')
        taken.discard(table)
        return None
    types, values = [], []
    for column, kinds, count in zip(columns, possible, filled):
        kinds = kinds if count else {}
        kind = next((k for k in ('integer', 'real', 'money') if k in kinds), None)
        if kind == 'money' and db.execute(f"SELECT ({' + '.join(f'MAX({q(column)} LIKE {chr(39)}%{s}%{chr(39)})' for s in '$€£')}) > 1 FROM raw").fetchone()[0]:
            notes.append(f'{table}.{column} was kept as text: it mixes currencies, which cannot be added up.')
            kinds, kind = {}, None
        if kind is None and 'day_first' in kinds and 'month_first' in kinds:
            # Every value fits both orders. If they agree (05/05/2025) nothing is lost by choosing.
            if db.execute(f'SELECT 1 FROM raw WHERE as_date({q(column)}, 1) IS NOT as_date({q(column)}, 0) LIMIT 1').fetchone():
                notes.append(f'{table}.{column} was kept as text: its dates could be day/month or month/day. Export them as YYYY-MM-DD to use them.')
            else:
                kind = 'day_first'
        elif kind is None:
            kind = next((k for k in ('day_first', 'month_first') if k in kinds), None)
        types.append({'integer': 'INTEGER', 'real': 'REAL', 'money': 'REAL'}.get(kind, 'TEXT'))
        name_ = q(column)
        values.append({'integer': f'CAST({name_} AS INTEGER)', 'real': f'CAST({name_} AS REAL)', 'money': f"CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE({name_},',',''),'$',''),'€',''),'£',''),' ','') AS REAL)",
                       'day_first': f'as_date({name_}, 1)', 'month_first': f'as_date({name_}, 0)'}.get(kind, name_))
    # A key names the rows of this table: "id", or "order_id" in orders.
    key = next((c for c in columns if (tokens(c) == {'id'} or is_identifier(c) and tokens(c) - {'id', 'key'} == tokens(table))
        and db.execute(f'SELECT COUNT(*) = COUNT({q(c)}) AND COUNT(*) = COUNT(DISTINCT {q(c)}) FROM raw').fetchone()[0]), None)
    return {'table': table, 'columns': columns, 'types': types, 'values': values, 'key': key, 'rows': total}


def finish(db, spec):
    q = lambda n: '"' + n.replace('"', '""') + '"'
    lines = [f"{q(c)} {t}{' PRIMARY KEY' if c == spec['key'] else ''}" for c, t in zip(spec['columns'], spec['types'])]
    db.execute(f"CREATE TABLE main.{q('loading ' + spec['table'])} ({', '.join(lines)})")
    db.execute(f"INSERT INTO main.{q('loading ' + spec['table'])} SELECT {', '.join(spec['values'])} FROM raw")
    db.execute('DROP TABLE temp.raw')


def link(db, specs, notes):
    """Declare customer_id → customers when every stored customer_id exists there."""
    q = lambda n: '"' + n.replace('"', '""') + '"'
    for spec in specs:
        links = []
        for column, kind in zip(spec['columns'], spec['types']):
            if not is_identifier(column) or column == spec['key']:
                continue
            wanted = tokens(column) - {'id', 'key'}
            targets = [t for t in specs if t is not spec and t['key'] and (tokens(t['table']) == wanted or t['key'] == column) and wanted]
            if len(targets) != 1:
                continue
            target = targets[0]
            if kind != target['types'][target['columns'].index(target['key'])]:
                notes.append(f"{spec['table']}.{column} was not linked to {target['table']}: one holds numbers and the other text.")
                continue
            missing = db.execute(f"SELECT COUNT(*) FROM {q('loading ' + spec['table'])} WHERE {q(column)} IS NOT NULL AND {q(column)} NOT IN (SELECT {q(target['key'])} FROM {q('loading ' + target['table'])})").fetchone()[0]
            if missing:
                notes.append(f"{spec['table']}.{column} was not linked to {target['table']}: {missing:,} rows name one that is not in that file.")
            else:
                links.append(f"FOREIGN KEY ({q(column)}) REFERENCES {q(target['table'])}({q(target['key'])})")
                notes.append(f"Linked {spec['table']}.{column} to {target['table']}.")
        lines = [f"{q(c)} {t}{' PRIMARY KEY' if c == spec['key'] else ''}" for c, t in zip(spec['columns'], spec['types'])]
        db.execute(f"CREATE TABLE {q(spec['table'])} ({', '.join(lines + links)})")
    for spec in specs:
        db.execute(f"INSERT INTO {q(spec['table'])} SELECT * FROM {q('loading ' + spec['table'])}")
        db.execute(f"DROP TABLE {q('loading ' + spec['table'])}")


def build(files):
    """(database bytes, notes) for spreadsheet files given as (name, content)."""
    if len(files) > MAX_FILES:
        raise DatabaseRegistryError(f'Import at most {MAX_FILES} files at once.')
    csv.field_size_limit(1024 * 1024)
    notes, taken, specs = [], set(), []
    with tempfile.TemporaryDirectory(prefix='veyra-import-') as folder:
        path = Path(folder) / 'import.db'
        with closing(sqlite3.connect(path)) as db:
            db.execute('PRAGMA journal_mode=OFF')
            db.execute('PRAGMA synchronous=OFF')
            db.create_function('as_date', 2, lambda v, day_first: None if v is None else _date(v, bool(day_first)), deterministic=True)
            for filename, content in files:
                stem, suffix = Path(filename).stem, Path(filename).suffix.casefold()
                if suffix in ('.xlsx', '.xlsm'):
                    found = list(sheets(filename, content))
                    parts = [(stem if len(found) == 1 else title, f'Sheet {title} in {filename}', rows) for title, rows in found]
                elif suffix in SPREADSHEETS:
                    parts = [(stem, filename, csv_rows(filename, content))]
                else:
                    raise DatabaseRegistryError(f'{filename} cannot be imported with spreadsheets. Use CSV or .xlsx files, or upload one SQLite database.')
                for name, label, rows in parts:
                    spec = load(db, name, label, rows, taken, notes)
                    if spec:
                        finish(db, spec)
                        specs.append(spec)
            if not specs:
                raise DatabaseRegistryError('These files have no rows to import.')
            link(db, specs, notes)
            db.commit()
            db.execute('VACUUM')
        summary = 'Imported ' + ', '.join(f"{s['table']} ({s['rows']:,} row{'' if s['rows'] == 1 else 's'})" for s in specs) + '.'
        return path.read_bytes(), [summary, *notes]
