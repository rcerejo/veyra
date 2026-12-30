"""Reading "average days between signup and first order": the time from one dated event to another.

An event is named by a date column ("signup", "ship date"), by the rows that hold one ("refund",
"first order"), or by a defined count of such rows ("completed order"). Both events have to be on the
same row, or the later one on rows that belong to the earlier. Every word between the two events has
to be an ordinary one. The later event can be somebody's first, second, third or last row, and "days between
orders" runs from each row to the same person's next.
"""
import re

from app.query_engine.contracts import DefinitionError, key, route
from app.query_engine.naming import is_date_name, phrase, singular, words
from app.schemas.analysis import Condition, Metric

AVERAGE, MEDIAN = 'average|avg|mean|typical|usual|normal', 'median'
LONG, SHORT = 'longest|maximum|max|greatest|most', 'shortest|minimum|min|least|fewest'
USUALLY = r'(?:on average|usually|typically|normally|generally)'
LEAD = re.compile(rf'''\b(?:
    (?:how\ many\s+|(?:the\s+)?(?:number|count)\ of\s+)?
    (?P<how>(?:(?:{AVERAGE}|{MEDIAN}|{LONG}|{SHORT}|number\ of|calendar|elapsed)\s+)*)
    (?:days?|time|gap|interval|delay|lag|wait|length\ of\ time)\b
    |(?:takes?|took|taking|waits?|waited|waiting)\ (?:the\ )?(?P<ranked>longest|shortest)(?:\ (?:time|wait))?(?=\ (?:to|for)\b)
    |(?P<any>longest|shortest)\ (?:that\ )?(?:anyone|anybody|any\ \w+)\ (?:has\ |had\ |have\ |ever\ )*(?:waited|took|taken|wait|takes?)\b
    |how\ (?:long|quickly|soon|fast)\b)''', re.X)
# "Average delivery time", "average signup to first order time": the noun comes last.
TRAILING = r'\s+(?:time|delay|lag|gap|wait|days)\b(?:\s+in\s+(?:whole\s+|calendar\s+)?days\b)?'
LAST = re.compile(rf'\b(?P<how>(?:(?:{AVERAGE}|{MEDIAN}|{LONG}|{SHORT})\s+)+)(?=(?:[a-z-]+\s+){{0,5}}[a-z-]+{TRAILING})')
PLACES = {'first': 'first', 'initial': 'first', '1st': 'first', 'second': 'second', '2nd': 'second', 'third': 'third', '3rd': 'third', 'last': 'last', 'latest': 'last', 'final': 'last',
    'next': 'next', 'subsequent': 'next', 'consecutive': 'next', 'successive': 'next'}
# Every other word that may stand between the lead and the events, or between the two events.
JOINING = set('''a an the their its his her our any to of in from between and until till after since following on average usually typically normally generally
    it is was does do did he she they take takes took taken taking that which there are were being be get getting go going pass passes passed elapse elapses elapsed spent needed required for
    someone somebody people person new each days day time date place placing placed wait waits waiting make making made have having had got receive receiving received issue issued then very own'''.split()) | set(PLACES)
LATER = re.compile(r'\b(?:fourth|fifth|previous|repeat|4th|5th|\d+th)\b')
WITHIN = re.compile(r'\s*\bwithin\s+(?:the\s+first\s+)?(\d+|a|one|two|three|four|five|six|seven|eight|nine|ten)\s+(days?|weeks?)\s+(?:of|after|from|since)\s+(?:their\s+|the\s+)?')
COUNTED = r'\b(?:how\s+many|(?:number|count|percentage|percent|share|proportion|fraction)\s+of|%\s+of)\s+(?:the\s+|our\s+|all\s+)?$'
SIGNS = {'signup', 'sign', 'signed', 'joined', 'join', 'registered', 'registration', 'created', 'enrolled'}
SIGNING = ('signup', 'sign up', 'signing up', 'signed up', 'registration', 'registering', 'registered', 'joining', 'joined', 'enrolment', 'enrollment', 'enrolling', 'enrolled')
BUYING = ('purchase', 'purchasing', 'buying', 'buy', 'bought', 'ordering', 'ordered')
SUMMARY = {'average': 'Average', 'median': 'Median', 'max': 'Longest', 'min': 'Shortest'}


def stem(column):
    return ' '.join(w for w in words(column) if w not in ('date', 'timestamp', 'datetime', 'at', 'on', 'time', 'day'))


def forms(name):
    """ "shipped" is also "shipping" and "shipment"."""
    if not name.endswith('ed') or ' ' in name:
        return {name, 'payment', 'paying'} if name == 'paid' else {name}
    base = name[:-2]
    bases = {base, base + 'e', *([base[:-1]] if len(base) > 2 and base[-1] == base[-2] else [])}
    return {name, base + 'ing', base + 'y', *bases, *(b + 'ment' for b in bases)}


def own_date(reader, table):
    """The date of a row itself: its one main date, or the one named after it, as ordered_at is for orders."""
    if found := reader.date_of(table):
        return found
    noun = singular(words(table)[-1])
    named = [c.name for c in reader.catalog.tables[table].columns if is_date_name(c.name) and noun in forms(stem(c.name))]
    return named[0] if len(named) == 1 else None


def purchase_rule(reader):
    """The one table of purchases, and the defined measure that says which of its rows are purchases, if any."""
    catalog = reader.catalog
    bought = {t for _, t in reader.table_names() if catalog.tables[t].foreign_keys and own_date(reader, t) and singular(words(t)[-1]) in ('order', 'sale', 'purchase', 'transaction')}
    if len(bought) != 1:
        return None
    table = bought.pop()
    people = {parent for _, parent in reader.parents(table) if not catalog.tables[parent].foreign_keys}
    return table, next((m for m in map(reader.purchases, sorted(people)) if m and m.table == table and m.date and '.' not in m.date and all(c.table == table for c in m.only)), None)


def purchase_words(reader):
    """Where "first purchase" or "between purchases" ends a wait, and the workspace says what a purchase is, so that it is not read as any order."""
    if not LEAD.search(reader.text) and not WITHIN.search(reader.text) or not (sale := purchase_rule(reader)) or not sale[1]:
        return []
    return [m.span('it') for m in re.finditer(rf'(?:\b(?:between|{"|".join(PLACES)}) (?:their )?|(?=purchase within\b))\b(?P<it>purchases?)\b', reader.text)]


def vocabulary(reader):
    """Every way to name an event: {words: [(table, column, conditions, is it named by its rows)]}."""
    catalog, found = reader.catalog, {}

    def add(text, *event):
        text = ' '.join(key(text))
        if text and event not in found.setdefault(text, []):
            found[text].append(event)
    for table in catalog.tables.values():
        for column in table.columns:
            if not is_date_name(column.name):
                continue
            short = stem(column.name)
            named = {phrase(column.name), *forms(short), *([f'{short} date'] if short else [])}
            if SIGNS & set(words(column.name)) and not table.foreign_keys:
                named |= set(SIGNING)
            for text in named:
                add(text, table.name, column.name, (), False)
    for text, table in reader.table_names():
        if catalog.tables[table].foreign_keys and (column := own_date(reader, table)):
            for name in (text, f'{singular(text)}ed', f'{singular(text)}ing'):
                add(name, table, column, (), True)
    for metric in reader.known.metrics.values():
        own = metric.date and '.' not in metric.date and all(c.table == metric.table for c in metric.only)
        if own and metric.kind == 'count' and catalog.tables[metric.table].foreign_keys:
            for text in (metric.name, *metric.also_called):
                add(text, metric.table, metric.date, tuple(metric.only), True)
    if (sale := purchase_rule(reader)):
        table, rule = sale
        for text in BUYING:
            if text not in ('ordering', 'ordered') or rule is None:
                add(text, table, rule.date if rule else own_date(reader, table), tuple(rule.only) if rule else (), True)
            else:
                add(text, table, own_date(reader, table), (), True)
    return found


def read_elapsed(reader):
    """Put the measure on the reader and take its words out of the text, if the question asks for one."""
    from app.query_engine.reading import Unread
    if (within := WITHIN.search(reader.text)) and read_within(reader, within):
        return
    lead = LEAD.search(reader.text)
    last = LAST.search(reader.text)
    if last and (not lead or last.start() < lead.start() and re.fullmatch(r'time|delay|lag|gap|wait|days', lead[0])):
        lead = last
    else:
        last = None
    if not lead or any(s < lead.end() and lead.start() < e for _, s, e in reader.spans if reader.known[_].kind == 'elapsed'):
        return
    if re.search(r'\b(?:total|sum of|combined)\s+(?:the\s+)?(?:number of\s+)?$', reader.text[:lead.start()]):
        return  # Waits added together are another figure, and rarely a useful one.
    named = vocabulary(reader)
    events = [(owner, s, e) for owner, s, e in reader.phrases([(text, text) for text in named]) if s >= lead.end()]
    people = [(s, e) for _, s, e in reader.phrases([(n, t) for n, t in reader.table_names() if not reader.catalog.tables[t].foreign_keys])]
    values = reader.values()

    def joined(start, end):
        """(the ordinary words, the stored values) from here to there, or None when any other word stands in between."""
        said = [v for v in values if start <= v[0] and v[1] <= end]
        text = reader.text[start:end]
        for s, e, *_ in sorted([*said, *[p for p in people if start <= p[0] and p[1] <= end]], reverse=True):
            text = text[:s - start] + ' ' * (e - s) + text[e - start:]
        found = re.findall(r"[^\W_]+(?='s\b)?", text)
        found = [w for w in found if w != 's']
        return (found, said) if set(found) <= JOINING and not re.search(r'[.?!;:]', text) else None
    if events and (m := LATER.search(reader.text[lead.end():events[-1][2]])) and re.match(r'\W*(?:\w+\s+){0,4}(?:between|from|to)\b', reader.text[lead.end():]):
        reader.sure = reader.defined = True
        raise Unread(f'I can measure to the first, second, third, last or next one, but not to the {m[0]} one.', 'unsupported')
    if not events or (first_gap := joined(lead.end(), events[0][1])) is None:
        return
    one, two = events[0], next(iter(events[1:]), None)
    gap = joined(one[2], two[1]) if two else None
    link = set(gap[0]) & {'and', 'to', 'until', 'till', 'after', 'since', 'from'} if gap else set()
    places = [[PLACES[w] for w in g if w in PLACES] for g in (first_gap[0], gap[0] if gap else [])]
    if not link and 'after' in first_gap[0]:
        link = {'after'} if gap else set()  # "How long after signing up do customers place their first order".
        forward = True
    else:
        forward = not link & {'after', 'since', 'from'}
    if not link:
        two = None
    between = 'between' in first_gap[0]
    tail = re.match(TRAILING, reader.text[(two or one)[2]:]) if last else None
    if last and not tail:
        return
    ranked = lead.re is LEAD and lead['ranked']
    more = re.match(r'\s*(?:,|and|or|to|until|till|after|since|from|following|before)\b', reader.text[one[2]:])
    # "Between orders", "between the first and second order", "from first to last order": one kind of row, named once.
    own = two is None and not more and (between and places[0] in ([], ['next']) and 'and' not in first_gap[0]
        or len(places[0]) == 2 and places[0][0] == 'first' and places[0][1] in ('second', 'third', 'last') and {'and', 'to', 'until'} & set(first_gap[0]))
    alone = own or tail or ranked or {'to', 'until', 'till', 'wait', 'do', 'does', 'did'} & set(first_gap[0])
    if two is None and (not own and between or not alone or more) or not own and max(map(len, places)) > 1:
        return
    if two and not between and link <= {'and'} or first_gap[1] and not places[0] and not own or gap and gap[1] and not places[1]:
        return
    ends = [(named[one[0]], places[0][-1] if places[0] else None, first_gap[1]), (named[two[0]], places[1][0] if places[1] else None, gap[1]) if two else None]
    if two and not between and not forward:
        ends.reverse()
    elif two is None:
        ends = [None, ends[0]]
    if two and named[one[0]] is named[two[0]] and ends[0][1] in (None, 'first') and ends[1][1] not in (None, 'first'):
        own = ends[1][1] != 'next' and ends[0][1] == 'first' or ends[1][1] == 'next' and ends[0][1] is None  # "From the first order to the second order".
        if not own:
            return
        ends = [None, ends[1]]
    if own:
        return measure_own(reader, lead, ends[1], one, two)
    pairs = fits(reader, *ends)
    if not pairs and two and between:
        pairs = fits(reader, *reversed(ends))
        ends.reverse()
    if two is None and not places[0] and not pairs:
        return
    reader.sure = reader.defined = True
    said = reader.original[lead.start():(two or one)[2]]
    if not pairs and (named_values := [v for e in ends if e for v in e[2]]):
        value = reader.original[named_values[0][0]:named_values[0][1]]
        raise Unread(f'"{value}" does not describe the rows in "{said}" themselves, so it cannot pick which one ends the wait.', 'unsupported')
    if not pairs:
        raise Unread(f'I read "{said}" as the time from one event to another, but no single link in this database joins those two dates. Name two dates of the same rows, or a date and the first of the rows that belong to it.', 'unsupported')
    if len(pairs) > 1:
        raise Unread(f'"{said}" could mean more than one pair of dates: {" or ".join(f"{phrase(a[0])} {phrase(a[1])} to {phrase(b[0])} {phrase(b[1])}" for a, b, _ in pairs[:3])}. Name the dates themselves.')
    start, end, only = pairs[0]
    if ends[0] and ends[0][1]:
        raise Unread(f'I can measure from a date that is held once, such as when someone signed up. I cannot start from the {ends[0][1]} {singular(phrase(start[0]))}.', 'unsupported')
    nested = start[0] != end[0]
    person = singular(phrase(start[0]))
    noun = singular(phrase(end[0])) if end[3] else f'{stem(end[1]) or phrase(end[1])} date'
    pick = ends[1][1] if nested else None
    if pick == 'next':
        raise Unread(f'Say which {noun} ends the wait: the first, second, third or last.', 'unclear')
    first = bool(pick)
    if nested and not first and not reader.catalog.tables[start[0]].foreign_keys:
        at = two[1] if two and ends[1][0] is named[two[0]] else one[1]
        raise Unread(f'One {person} can have many {phrase(end[0])}, so say which one ends the wait.', 'unclear', [f'{reader.original[:at]}first {reader.original[at:]}'])
    kept = ' '.join(phrase(str(v)) for rule in only for v in rule.values if rule.keep == 'only' and v is not None and rule.table == end[0])
    ending = f"{pick + ' ' if first else ''}{kept + ' ' if kept and end[3] else ''}{noun}"
    since = f'{stem(start[1]) or phrase(start[1])} date' if not start[3] else singular(phrase(start[0]))
    kind = summary(reader, lead)
    own = f' only where {conditions(only)},' if only else f' whatever kind of {singular(phrase(end[0]))} it is,' if first else ''
    counts = f'Each {person} with {"a" if ending[0] not in "aeiou" else "an"} {ending} counts once; the rest are left out.' if first else f'Each row of {phrase(end[0])} with both dates counts once.'
    which = {'first': 'earliest ', 'last': 'latest '}.get(pick, f'{pick} ') if first else ''
    detail = f'{SUMMARY[kind]} number of whole days from the {phrase(start[1])} in {phrase(start[0])} to the {which}{phrase(end[1])} in {phrase(end[0])},{own} by calendar date. {counts} A period applies to the {phrase(start[1])}.'
    metric = Metric(id=f"{kind}_days:{start[0]}.{start[1]}:{f'{pick}:' if first else ''}{end[0]}.{end[1]}{ident(only)}"[:240],
        name=f'{SUMMARY[kind]} days from {since} to {ending}'[:120], kind='elapsed', table=end[0], column=end[1], date=f'{start[0]}.{start[1]}', first=first, pick=pick or 'first', summary=kind, only=list(only), description=detail[:500])
    if two is None:
        reader.readings.append((reader.original[lead.start():one[2]], f'counted from the {since} of {phrase(start[0])}'))
    for said, event in ((one, start if ends[0] and named[one[0]] is ends[0][0] else end), (two, end if two and named[two[0]] is ends[1][0] else start)):
        if said and set(key(said[0])) - set(key(event[1])) - set(key(event[0])):
            reader.readings.append((reader.original[said[1]:said[2]], f'{phrase(event[1])} in {phrase(event[0])}' + ''.join(f", where {phrase(r.column)} is {'not ' * (r.keep != 'only')}{' or '.join(map(str, r.values))}" for r in event[2])))
    place(reader, metric, lead.start(), (two or one)[2], tail.end() if tail else 0, start, end)


def read_within(reader, within):
    """ "How many customers placed an order within 30 days of signing up": an order on that day or up to 30 days later."""
    from app.query_engine.reading import NUMBERS, Unread
    named = vocabulary(reader)
    events = reader.phrases([(text, text) for text in named])
    start = next(((named[o], s, e) for o, s, e in events if s == within.end()), None)
    end = next(((named[o], s, e) for o, s, e in reversed(events) if e == within.start()), None)
    text = reader.text
    for a, b, *_ in reader.values():
        text = text[:a] + ' ' * (b - a) + text[b:]
    people = [(t, s, e) for t, s, e in reader.phrases([(n, t) for n, t in reader.table_names()]) if re.search(COUNTED, text[:s])]
    if not start or not end or len(people) != 1:
        return
    table, _, after = people[0]
    between = text[after:end[1]]
    # "Customers who signed up in 2025 placed an order": the period says which people are meant.
    between = re.sub(r'^\s*(?:who|that)\s+(?:signed up|joined|registered)\s+(?:in|during|since|before|after|last|this)\b[\w\s,-]*?(?=\s(?:placed|made|ordered|bought|got|had|received)\b)', '', between)
    said = re.findall(r'\w+', between)
    pick = next((PLACES[w] for w in said if w in PLACES), 'first')
    if not set(said) <= JOINING | {'who', 'with'} or pick == 'next' or re.search(r'[.?!;:]', between):
        return
    found = [f for f in fits(reader, (start[0], None, []), (end[0], pick, [])) if f[0][0] == table and f[1][0] != table and f[1][3]]
    if len(found) != 1:
        return
    (_, since, *_), (rows, date, *_), only = found[0]
    noun = f"{' '.join(phrase(str(v)) for r in only for v in r.values if r.keep == 'only' and v is not None)} {singular(phrase(rows))}".strip()
    days = (int(within[1]) if within[1].isdigit() else 1 if within[1] == 'a' else NUMBERS[within[1]]) * (7 if within[2].startswith('week') else 1)
    if days > 100_000:
        raise Unread('That is too many days.')
    begun = f'{stem(since) or phrase(since)} date'
    metric = Metric(id=f'average_days:{table}.{since}:{pick}:{rows}.{date}:since{ident(only)}'[:240], name=f'Average days from {begun} to {pick} {noun} on or after it'[:120], kind='elapsed', table=rows, column=date, date=f'{table}.{since}',
        first=True, pick=pick, since=True, summary='average', only=list(only), description=f'Whole days from the {phrase(since)} in {phrase(table)} to the {pick} {noun} on or after it, by calendar date. Earlier ones do not count.')
    reader.readings.append((reader.original[end[1]:start[2]].strip(), f"{'an' if noun[0] in 'aeiou' else 'a'} {noun} from the {begun} to {days} days later" if pick == 'first' else f'the {pick} {noun} from the {begun} on, at most {days} days later'))
    for w in re.finditer(rf'\b(?:{"|".join(PLACES)})\b', reader.text[after:end[1]]):
        reader.take(after + w.start(), after + w.end())
    place(reader, metric, end[1], start[2], 0, found[0][0], found[0][1])
    reader.limits.append(('lte', days, start[2], start[2]))
    return True


def place(reader, metric, begin, finish, extra, start, end):
    """Make this the measure of the question, and take its words out of the text."""
    name = reader.make(metric)
    if name == metric.id:
        reader.known.local[name] = metric
    reader.elapsed = (begin, finish, start, end)
    # Names of other measures inside these words were part of them.
    reader.spans = sorted([(name, begin, finish), *[x for x in reader.spans if x[2] <= begin or x[1] >= finish]], key=lambda x: x[1])
    reader.metrics = list(dict.fromkeys(m for m, _, _ in reader.spans))
    reader.take(begin, finish + extra)
    reader.grab(rf'\b{USUALLY}\b')
    reader.grab(r'\b(?:takes?|took|taking|waited|waits?)\b')
    reader.sure = reader.defined = True


def people_of(reader, table):
    """The one table of people or things, holding no links itself, that these rows belong to directly."""
    found = {parent for pairs, parent in reader.parents(table) if len(pairs) == 1 and not reader.catalog.tables[parent].foreign_keys and leads(reader, table, parent)}
    return found.pop() if len(found) == 1 else None


def measure_own(reader, lead, event, one, two):
    """ "Days between orders", "from the first to the second order": from one row to a later one of the same customer."""
    from app.query_engine.reading import Unread
    rows = [(b, limits(event[2], b)) for b in event[0] if b[3]]
    rows = [(b, extra) for b, extra in rows if extra is not None]
    said = reader.original[lead.start():(two or one)[2]]
    if len({(b[0], b[1], ident(b[2])) for b, _ in rows}) != 1:
        return
    (table, column, only, _), extra = rows[0]
    reader.sure = reader.defined = True
    if not (people := people_of(reader, table)):
        raise Unread(f'I read "{said}" as the time from one {singular(phrase(table))} to another, but cannot tell whose they are: {phrase(table)} do not belong to one kind of person or thing.', 'unsupported')
    only, pick, kind = [*only, *extra], event[1] or 'next', summary(reader, lead)
    noun, person = singular(phrase(table)), singular(phrase(people))
    kept = ' '.join(phrase(str(v)) for r in only for v in r.values if r.keep == 'only' and v is not None)
    noun = f'{kept} {noun}'.strip()
    own = f' only where {conditions(only)},' if only else ''
    if pick == 'next':
        name = f"{SUMMARY[kind]} days from one {noun} to the same {person}'s next"
        detail = f'{SUMMARY[kind]} number of whole days from each row of {phrase(table)} to the next one of the same {person},{own} by calendar date. Each gap counts once, so a {person} with many counts more. A period applies to the earlier {phrase(column)}.'
    else:
        name = f'{SUMMARY[kind]} days from first {noun} to {pick} {noun}'
        detail = f'{SUMMARY[kind]} number of whole days from the first to the {pick} {phrase(column)} of each {person} in {phrase(table)},{own} by calendar date. A {person} with fewer is left out. A period applies to the first {phrase(column)}.'
    metric = Metric(id=f'{kind}_days:{table}.{column}:{pick}:{people}{ident(only)}'[:240], name=name[:120], kind='elapsed', table=table, column=column, date=f'{table}.{column}', start=people, first=True, pick=pick, summary=kind, only=only, description=detail[:500])
    if only and set(key(one[0])) - set(key(table)):
        reader.readings.append((reader.original[one[1]:one[2]], f'{phrase(column)} in {phrase(table)}, where {conditions(only)}'))
    place(reader, metric, lead.start(), (two or one)[2], 0, (table, column, (), True), (table, column, (), True))


def ident(only):
    return ''.join(f':{r.column}:{r.keep}:{",".join(map(str, r.values))}' for r in only)


def conditions(only):
    return ' and '.join(f"{phrase(r.column)} is {'' if r.keep == 'only' else 'not '}{' or '.join(map(str, r.values))}" for r in only)


def limits(spans, event):
    """The stored values said beside an event, as conditions on its rows. None when one does not describe them."""
    found = []
    for _, _, owners in spans:
        mine = [(c, v) for (_, columns), v in owners.items() for c in columns if c.split('.')[0] == event[0]]
        if len(mine) != 1:
            return None
        found.append(Condition(table=event[0], column=mine[0][0].split('.', 1)[1], values=[mine[0][1]]))
    return found


def summary(reader, lead):
    """Average unless the question says otherwise. "Which region has the longest average time" ranks averages."""
    ranked = lead.re is LEAD and lead['ranked']
    how = lead['how'] or ranked or lead.re is LEAD and lead['any'] or ''
    extreme = re.search(rf'\b(?:({LONG})|({SHORT}))\b', how)
    if re.search(r'\bmedian\b', how) or not extreme and re.search(r'\bmedian\b', reader.text):
        kind = 'median'
        if not re.search(r'\bmedian\b', how):
            reader.grab(r'\bmedian\b')
    elif extreme and not ranked and not re.search(rf'\b(?:{AVERAGE})\b', how) and not re.search(r'\b(?:which|who|what (?!is|was|are|were)\w+)\b', reader.text[:lead.start()]):
        return 'max' if extreme[1] else 'min'
    else:
        kind = 'average'
        if not extreme and not re.search(rf'\b(?:{AVERAGE})\b', how) and not re.search(rf'\b(?:{USUALLY})\b', reader.text):
            reader.readings.append((reader.original[lead.start():lead.end()], 'the average, as no other summary is named'))
    if extreme:
        reader.longest = bool(extreme[1])  # Read as a ranking later on.
    return kind


def fits(reader, start, end):
    """The pairs of dates these two names can mean: one row holding both, or rows that belong to the start."""
    found = []
    for b in end[0]:
        if start is None:
            homes = [t.name for t in reader.catalog.tables.values() if not t.foreign_keys and t.name != b[0] and leads(reader, b[0], t.name)]
            begins = [(t, c.name, (), False) for t in homes for c in reader.catalog.tables[t].columns if is_date_name(c.name)] if end[1] else []
            if not end[1] and (own := own_date(reader, b[0])) and own != b[1]:
                begins = [(b[0], own, (), False)]  # "How long does it take to ship an order" starts from the order.
            elif not end[1]:  # And "how long do refunds take" from the order that was refunded.
                owners = {parent for _, parent in reader.parents(b[0]) if reader.catalog.tables[parent].foreign_keys}
                begins = [(t, own, (), False) for t in sorted(owners) if (own := own_date(reader, t))]
        else:
            begins = start[0]
        for a in begins:
            if a[0] == b[0]:
                ok = a[1] != b[1] and not end[1]
            else:
                ok = leads(reader, b[0], a[0])
            if not ok or end[1] and a[2] or start and start[2] and a[0] == b[0]:
                continue
            only = list(a[2]) + list(b[2])
            for spans, event in ((start[2] if start else [], a), (end[2], b)):
                for _, _, owners in spans:
                    mine = [(c, v) for (_, columns), v in owners.items() for c in columns if c.split('.')[0] == event[0]]
                    if len(mine) != 1 or end[1] and event is a:
                        only = None
                        break
                    only.append(Condition(table=event[0], column=mine[0][0].split('.', 1)[1], values=[mine[0][1]]))
                if only is None:
                    break
            if only is not None:
                found.append((a, b, only))
    # "Order" is the rows and also the start of order_date. One date is one reading, named by its rows after "first".
    found.sort(key=lambda f: not (end[1] and f[1][3]))
    return [f for i, f in enumerate(found) if not any((f[0][:2], f[1][:2], f[2]) == (g[0][:2], g[1][:2], g[2]) for g in found[:i])]


def leads(reader, child, parent):
    try:
        return bool(route(reader.catalog, child, parent))
    except DefinitionError:
        return False


def check_period(reader):
    """ "...to first order in 2025" could date either event. "...for customers who signed up in 2025" cannot."""
    from app.query_engine.reading import SIGNED, Unread
    if not reader.elapsed:
        return
    _, after, start, end = reader.elapsed
    text = reader.whole_text
    if start == end:
        return check_own_period(reader, start)
    names = lambda t: [phrase(t), *{singular(phrase(t)), phrase(t).split()[-1], singular(phrase(t).split()[-1])}]
    dated = [stem(start[1]), phrase(start[1])] + (names(start[0]) if reader.catalog.tables[start[0]].foreign_keys else [])
    marks = '|'.join(re.escape(w) for w in filter(None, dated)) + (f'|{SIGNED[2:-2]}' if SIGNS & set(words(start[1])) else '')
    for w in reader.windows:
        if getattr(w, 'used', False):
            continue
        before = text[after:w.start] if w.start >= after else text[:w.start]
        if re.search(rf'\b(?:{marks})\b(?:\s+(?:up|date|dated|placed|made|was|were|is|that|which|in|on|during|from|within|of|for|over|between|since|before|after|the|a))*\s*$', before):
            continue
        if len(reader.windows) > 1 and w is not reader.windows[0] and re.fullmatch(r'\s*(?:,|and|vs\.?|versus|against|compared (?:to|with)|with|to|or|\s)*\s*', text[reader.windows[0].end:w.start]):
            continue
        said, people = reader.original[w.start:w.end].strip(), phrase(start[0])
        doing = 'who signed up' if SIGNS & set(words(start[1])) else '' if reader.catalog.tables[start[0]].foreign_keys else f'whose {phrase(start[1])} was'
        rest = re.sub(r'\s*\b(?:in|during|over|for|on|within|of|from)?(?:\s+the)?\s*$', '', reader.original[:w.start]) + reader.original[w.end:]
        joint = '' if re.match(r'(?:last|this|since|before|after|today|yesterday|in)\b', said, re.I) else 'in '
        option = f"{rest.strip(' ,?.')} for {' '.join(filter(None, (people, doing, joint + said)))}?"
        raise Unread(f'"{said}" could be about the {phrase(start[1])} or the {"first " if reader.component(reader.metrics[0]).first else ""}{phrase(end[1])}. A period can only pick {people} by their {phrase(start[1])} here, so say that this is what you mean.',
            'unclear', [option[0].upper() + option[1:]] if len(reader.windows) == 1 else [])


def check_own_period(reader, event):
    """ "Days between orders in 2026": a period picks the order each wait starts from, so the question has to say so."""
    from app.query_engine.reading import Unread
    metric = reader.component(reader.metrics[0])
    noun = singular(phrase(event[0]))
    which = f'each earlier {noun}' if metric.pick == 'next' else f'the first {noun}'
    if (w := next((w for w in reader.windows if not getattr(w, 'used', False)), None)):
        said = reader.original[w.start:w.end].strip()
        if not re.search(r'\b(?:starting|beginning|counted|counting)\s+(?:from\s+)?(?:\w+\s+){0,4}$', reader.whole_text[:w.start]):
            rest = re.sub(r'\s*\b(?:in|during|over|for|on|within|of|from)?(?:\s+the)?\s*$', '', reader.original[:w.start]) + reader.original[w.end:]
            joint = '' if re.match(r'(?:last|this|since|before|after|today|yesterday|in)\b', said, re.I) else 'in '
            option = f"{rest.strip(' ,?.')} starting {joint}{said}?"
            raise Unread(f'"{said}" could be about the {noun} a wait starts from or the one that ends it. A period can only pick {which} here, so say that this is what you mean.',
                'unclear', [option[0].upper() + option[1:]] if len(reader.windows) == 1 else [])
        reader.grab(r'\b(?:starting|beginning|counted|counting)\b')


__all__ = ['check_period', 'purchase_words', 'read_elapsed']
