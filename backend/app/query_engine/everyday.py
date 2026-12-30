"""Everyday phrasing, rewritten into questions the checked planner already answers.

Nothing here writes a filter, join or measure of its own. A question is reworded, or split
into parts ("average orders per user" is a count of orders and a count of users), and each
part is planned by plan_compositional, which refuses any word it cannot account for. Every
reading that a person could have meant differently is reported with the answer.
"""
from copy import copy
from dataclasses import dataclass, field, replace
import re

import sqlglot
from sqlglot import exp

from app.query_engine.compositional import CoverageError, compile_query, field_sql, parent_tables, plan_compositional
from app.query_engine.naming import is_identifier, phrase, singular, tokens, words
from app.query_engine.planner import MONTHS
from app.query_engine.semantic import SemanticResult
from app.schemas.query import QueryPlan, QueryRanking

NUMBER = dict(zip('one two three four five six seven eight nine ten'.split(), range(1, 11)))
N = r'(\d+|' + '|'.join(NUMBER) + ')'
MONTH = '|'.join(MONTHS)
# Names people use for codes stored in a country column.
COUNTRIES = {'united states': 'US', 'united states of america': 'US', 'america': 'US', 'usa': 'US', 'the states': 'US', 'united kingdom': 'GB', 'great britain': 'GB', 'britain': 'GB', 'uk': 'GB',
    'canada': 'CA', 'germany': 'DE', 'france': 'FR', 'spain': 'ES', 'italy': 'IT', 'india': 'IN', 'china': 'CN', 'japan': 'JP', 'brazil': 'BR', 'mexico': 'MX', 'australia': 'AU',
    'netherlands': 'NL', 'sweden': 'SE', 'norway': 'NO', 'denmark': 'DK', 'finland': 'FI', 'poland': 'PL', 'portugal': 'PT', 'ireland': 'IE', 'belgium': 'BE', 'austria': 'AT',
    'switzerland': 'CH', 'singapore': 'SG', 'south korea': 'KR', 'new zealand': 'NZ', 'south africa': 'ZA', 'argentina': 'AR', 'turkey': 'TR', 'indonesia': 'ID', 'philippines': 'PH'}
BOUGHT = ('purchase', 'order', 'sale', 'transaction')
LEAD = r'(?:please )?(?:(?:can|could) you )?(?:(?:show|give|tell|get|find|list)(?: me)? )?(?:(?:what|which) (?:is|are|was|were) )?(?:the |our |my )?'


@dataclass
class Answer:
    result: SemanticResult
    readings: list = field(default_factory=list)  # (words, meaning)
    parts: list = field(default_factory=list)     # compositions behind a combined answer
    labels: dict = field(default_factory=dict)


def ask(text, meaning, answer):
    answer.readings.append((text, meaning))
    return answer


def tidy(question):
    """Swap words for others with exactly the same meaning."""
    text = re.sub(r'\s+', ' ', question.strip())
    for pattern, new in (
            (r'(?<=\S)\s*>=\s*(?=\d)', ' at least '), (r'(?<=\S)\s*<=\s*(?=\d)', ' at most '),
            (r'(?<=\S)\s*>\s*(?=\d)', ' over '), (r'(?<=\S)\s*<\s*(?=\d)', ' under '),
            (r'\b(?:above|exceeding|higher than|bigger than|larger than)(?= \$?\d)', 'over'), (r'\b(?:below|lower than|smaller than|fewer than)(?= \$?\d)', 'under'),
            (r'\$(?=\d)', ''), (r'(?<=\d),(?=\d{3}\b)', ''), (r'\b(?:past|previous)(?= (?:\d+ )?(?:day|week|month|quarter|year)s?\b)', 'last'),
            (r'\b(?:in|over|during|within|for) the (?=(?:last|this) )', 'in the '),
            (r"\b(did|do|does|have|has|is|are|was|were)n['’]t\b", r'\1 not'),
            (r'\bbroken down by\b|\bsplit by\b|\bgrouped by\b|\bfor each\b|\bacross\b', 'by'),
            (rf'\b({MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)\b', r'\1 \2'), (r'\b(jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b\.?', lambda m: next(n for n in MONTHS if n.startswith(m[1].lower()[:3])))):
        text = re.sub(pattern, new, text, flags=re.I)
    return text


def country_names(question, catalog, readings):
    """Read "Canada" as the stored code CA, only where a country column holds that code."""
    codes = {(t, c): {str(v) for v in values} for t, columns in catalog.samples.items() for c, values in columns.items() if tokens(c) & {'country', 'nation'}}
    stored = {v.casefold() for values in codes.values() for v in values}
    for name in sorted(COUNTRIES, key=len, reverse=True):
        code = COUNTRIES[name]
        if name in stored or not (places := [p for p, values in codes.items() if code in values]):
            continue
        changed = re.sub(rf'\b(?:the )?{name}\b', code, question, flags=re.I)
        if changed != question:
            readings.append((name.title() if len(name) > 3 else name.upper(), f'{places[0][0]}.{places[0][1]} = {code}'))
            question = changed
    return question


def between_dates(question, readings):
    def rewrite(match):
        first, second = match[1], match[2]
        year = re.search(r'\b20\d{2}\b', second)
        if re.match(r'20\d{2}-', first):
            return f'from {first} through {second} inclusive'
        return f"from {first}{'' if re.search(r'20[0-9]{2}', first) or not year else ' ' + year[0]} through {second}"
    day = rf'((?:{MONTH}) \d{{1,2}}(?:,? 20\d{{2}})?|20\d{{2}}-\d{{2}}-\d{{2}})'
    return re.sub(rf'\bbetween {day} and {day}\b', rewrite, question, flags=re.I)


def plan_question(question, catalog, today=None):
    answer = _plan(question, catalog, today)
    if answer.result.sql is None and re.search(r'\btotal\b', question, re.I):
        answer = total_column(question, catalog, today) or answer
    if answer.result.sql is None:
        # Only for questions that could not be read as written, so a name in the data always wins.
        readings = []
        plainer = colloquial(question, catalog, readings)
        if plainer != question:
            again = _plan(plainer, catalog, today)
            if again.result.sql is None and re.search(r'\btotal\b', plainer, re.I):
                again = total_column(plainer, catalog, today) or again
            if again.result.sql is not None:
                again.readings = [*dict.fromkeys([*readings, *again.readings])]
                return again
    return answer


MONEY = {'revenue', 'sale', 'amount', 'spend', 'spending', 'income', 'total', 'payment', 'turnover'}
PEOPLE = {'customer', 'user', 'client', 'member', 'person', 'subscriber', 'account', 'patient', 'student'}


def money_column(catalog):
    """The one column that holds money taken, or None when there is a choice to make."""
    from app.query_engine.compositional import numeric_fields
    found = [(t, c.name) for t in catalog.tables for c in numeric_fields(catalog, t) if tokens(c.name) & MONEY and not tokens(c.name) & {'quantity', 'count', 'tax', 'discount', 'refund'}]
    return found[0] if len(found) == 1 else None


def colloquial(question, catalog, readings):
    """Casual wording in the names this data uses. Each choice of a table or column is reported."""
    from app.query_engine.context import vocabulary
    known = vocabulary(catalog)
    text = tidy(question).rstrip('?.! ')

    def swap(pattern, new, meaning=None):
        nonlocal text
        found = re.search(pattern, text, re.I)
        if found:
            text = re.sub(r'\s+', ' ', re.sub(pattern, new, text, flags=re.I)).strip()
            if meaning:
                readings.append((found[0].strip(), meaning))
        return bool(found)
    swap(r"^(?:hey|hi|ok|so|please|gimme|give me|tell me|show me|i want to (?:know|see)|can you (?:tell|show|give) me|do you know|i'd like to (?:know|see))[ ,]+", '')
    swap(r'^(?:the )?(?:headcount|head count) of ', 'how many ')
    swap(r'\bwhats\b|\bwhat[\'’]s\b', 'what is')
    everyone = [t for t in catalog.tables if tokens(t) & PEOPLE and len(tokens(t)) == 1]
    who = phrase(everyone[0]) if len(everyone) == 1 else None
    if who:
        for word in ('folks?', 'people', 'shoppers?', 'persons?', 'buyers?', 'guys'):
            if not tokens(word.strip('?')) & known:
                swap(rf'\b{word}\b', who, f'the {everyone[0]} table')
        swap(rf'^(?:who|which {who}) (?:spends?|spent|paid|pays) the most\b', f'{who} spending the most')
        swap(rf'^((?:how many|number of) {who})(?: (?:have|has|did|who|that))? (?:signed up|joined|registered|sign up)$', r'\1', f'all rows in {everyone[0]}')
    column = money_column(catalog)
    if column:
        name, meaning = phrase(column[1]), f'{column[0]}.{column[1]}, all rows unless you filter them'
        swap(r'\bhow much(?: money)? (?:did|do|have|has) (?:we|i) (?:make|made|earn(?:ed)?|take in|taken in|bring in|brought in|sell|sold|collect(?:ed)?|get|got)\b', f'total {name}', meaning)
        swap(r'\bhow much(?: money)? (?:we|i) (?:made|earned|took in|brought in|sold|collected|got)\b', f'total {name}', meaning)
        if who:
            swap(rf'^{who} spending the most\b|^(?:who are )?(?:the |our |my )?(?:biggest|top|best) spenders\b', f'top 10 {who} by {name}', meaning)
        for word in ('revenue', 'sales', 'earnings', 'income', 'turnover', 'spending', 'spend', 'money'):
            if singular(word) not in known:
                swap(rf'\b{word}\b', name, meaning)
        swap(rf'\b(?:what|which) (day|week|month|year) (?:was|is) (?:the )?best for {name}\b|\b(?:what|which) (?:was|is) (?:the |our )?best (day|week|month|year) for {name}\b',
             lambda m: f'which {m[1] or m[2]} had the highest {name}')
    swap(r'\btypical\b', 'average', 'the average')
    places = [(t, c) for t, columns in catalog.samples.items() for c in columns if tokens(c) & {'country', 'city', 'region', 'state', 'location'}]
    for table in everyone:
        mine = [c for t, c in places if t == table]
        if len(mine) == 1:
            swap(rf'^where (?:do|are|did) (?:most of )?(?:the |our |my )?{phrase(table)}(?: (?:live|come from|based|located|from))?$', f'{phrase(table)} by {phrase(mine[0])}', f'{table}.{mine[0]}')
    swap(r'\b(?:placed|made) an? (?:order|purchase)\b', 'purchased')
    swap(r'\b(?:bought|purchased|ordered) nothing\b', 'never purchased')
    swap(r'^how (?:is|are|was|were) (?:the |our |my )?(.+?) (?:trending|developing|going|doing)(?: over time)?$', r'\1 by month', 'shown for each month')
    swap(r'^(.+?) (?:over time|trends?)$', r'\1 by month', 'shown for each month')
    # "Refunds" where refunded is a stored value of one column.
    for word in re.findall(r'\b[a-z]{4,}s\b', text, re.I):
        stem = singular(word.casefold())
        held = [(t, c, v) for t, columns in catalog.samples.items() for c, values in columns.items() for v in values if str(v).casefold() in (stem + 'ed', stem + 'd')]
        if stem not in known and len(held) == 1:
            table, field_, value = held[0]
            swap(rf'\b{word}\b', f'{value} {phrase(table)}', f'{phrase(table)} with {field_} = {value}')
    swap(r' (?:did|do|have) (?:we|you|i) (?:have|had|get|got|see|seen)$| (?:have|did) we$', '')
    return text


def total_column(question, catalog, today):
    """Read "total" as the column of that name, as in "top 5 customers by total".

    Planned under a stand-in name, because "total" on its own also means "add up".
    """
    from app.query_engine.compositional import numeric_fields
    holders = [t for t in catalog.tables if any(phrase(c.name) == 'total' for c in numeric_fields(catalog, t))]
    taken = {w for t in catalog.tables.values() for n in (t.name, *[c.name for c in t.columns]) for w in tokens(n)}
    stand_in = next((w for w in ('amount', 'revenue', 'spend', 'sale') if w not in taken), None)
    if len(holders) != 1 or stand_in is None or re.search(rf'\b{stand_in}s?\b', question, re.I):
        return None
    table = catalog.tables[holders[0]]
    real = next(c.name for c in table.columns if phrase(c.name) == 'total')
    other = copy(catalog)
    other.tables = {**catalog.tables, table.name: replace(table, columns=type(table.columns)(replace(c, name=stand_in) if c.name == real else c for c in table.columns))}
    answer = _plan(re.sub(r'\btotal\b', stand_in, question, flags=re.I), other, today)
    if answer.result.sql is None:
        return None
    swap = lambda model: type(model).model_validate_json(model.model_dump_json().replace(f'"column":"{stand_in}"', f'"column":"{real}"'))
    plan = swap(answer.result.plan)
    sql = compile_query(plan.composition) if plan.composition else answer.result.sql.replace(f'"{stand_in}"', f'"{real}"')
    said = lambda text: re.sub(rf'\b{stand_in}\b', 'total', str(text), flags=re.I)
    return Answer(SemanticResult(plan=plan, sql=sql), [('total', f'{table.name}.{real}'), *[(said(p), said(m)) for p, m in answer.readings if stand_in != p]],
        [swap(p) for p in answer.parts], {k: said(v) for k, v in answer.labels.items()})


def _plan(question, catalog, today=None, depth=0):
    """Plan a question as asked, else reworded, else built from parts."""
    readings = []
    asked = between_dates(country_names(tidy(question), catalog, readings), readings)
    inner = lambda text: _plan(text, catalog, today, depth + 1)
    if depth < 3:
        # These read differently from their literal grouping or row order, so they come first.
        for form in (total_rows, per_each, latest):
            try:
                answer = form(asked.rstrip('?.! '), catalog, inner)
            except CoverageError as exc:
                return Answer(SemanticResult(plan=QueryPlan(intent='unknown'), clarification=str(exc), suggestions=exc.suggestions), readings)
            if answer is not None and answer.result.sql is not None:
                answer.readings = [*dict.fromkeys([*readings, *answer.readings])]
                return answer
    direct = plan_compositional(asked, catalog, today=today)
    if direct.sql is not None:
        return Answer(direct, readings + list(direct.plan.composition.assumptions), [direct.plan.composition])
    if depth < 3:
        text = asked.rstrip('?.! ')
        for form in (typical_value, active_people, joined_then, percentage, growth, compare, related, extreme, median, listed_things, stored_event, common_kind, no_value, bare_list):
            try:
                answer = form(text, catalog, inner)
            except CoverageError as exc:
                return Answer(SemanticResult(plan=direct.plan, clarification=str(exc), suggestions=exc.suggestions), readings)
            if answer is not None and answer.result.sql is not None:
                answer.readings = [*dict.fromkeys([*readings, *answer.readings])]
                return answer
    return Answer(direct, readings)


def total_rows(text, catalog, inner):
    """"Total orders" counts orders, even where orders has a column named total."""
    match = re.fullmatch(LEAD + r'total (?:number of |count of )?(\w+)(.*)', text, re.I)
    table = match and table_named(match[1], catalog)
    if not table or not any(phrase(c.name) == 'total' for c in catalog.tables[table].columns):
        return None
    answer = inner(f'how many {match[1]}{match[2]}')
    return ask(f'total {match[1]}', f'the number of {phrase(table)}', answer) if answer.result.sql else None


def typical_value(text, catalog, inner):
    """"Order value" and "order size" mean the one amount an order holds."""
    from app.query_engine.compositional import numeric_fields
    from app.query_engine.ranking import ADDITIVE
    if re.fullmatch(r'(?:average|avg|what is (?:our|the) )?aov', text, re.I):
        text = 'average order value'
    match = re.search(r'\b(\w+) (?:value|size)\b', text, re.I)
    table = match and table_named(match[1], catalog)
    if not table:
        return None
    amounts = [c.name for c in numeric_fields(catalog, table) if tokens(c.name) & ADDITIVE]
    if len(amounts) != 1:
        raise CoverageError(f"Say which number {match[0]} means: {', '.join(c.name for c in numeric_fields(catalog, table)) or 'none is stored'}.")
    return ask(match[0], f'{table}.{amounts[0]}', inner(text[:match.start()] + phrase(amounts[0]) + ' of ' + phrase(table) + text[match.end():]))


def active_people(text, catalog, inner):
    """People with at least one row in the one table that records activity."""
    match = re.fullmatch(r'(?:how many|number of|count)(?: the)? active (\w+)(?: (?:are|were) there| do we have)?((?: (?:in|on|during|last|this|today|yesterday|since|from)\b.*)?)', text, re.I)
    if not match or not table_named(match[1], catalog):
        return None
    people = table_named(match[1], catalog)
    from app.query_engine.compositional import date_field, parse_dates, ref
    from app.schemas.query import CompositionalQuery, QueryMeasure
    logs = [(t.name, k.column) for t in catalog.tables.values() if tokens(t.name) & {'event', 'activity', 'visit'} for k in t.foreign_keys if k.target_table == people]
    if len(logs) != 1:
        raise CoverageError(f'Say what makes {match[1]} active, such as "How many {match[1]} have orders".')
    log, key = logs[0]
    if not match[2].strip():
        raise CoverageError(f'Say when, such as "How many active {match[1]} in the last 30 days".', [f'How many active {match[1]} this month', f'How many active {match[1]} in the last 30 days'])
    window = match[2].strip().casefold()
    dates = parse_dates(window, catalog, log)
    left = tokens(window) - set(MONTHS) - tokens('in on during last this today yesterday since from the week month year quarter day through to and inclusive')
    if {w for w in left if not re.fullmatch(r'\d+|q[1-4]', w)}:
        raise CoverageError('I could not read that period. Name a month, or say "last 30 days".')
    plan = CompositionalQuery(entity=log, measure=QueryMeasure(function='count', field=ref(log, key), distinct=True), dates=[dates], requested_operations=['distinct', 'date_window'])
    result = SemanticResult(plan=QueryPlan(intent='aggregation', metric='count', relevant_tables=[log], composition=plan), sql=compile_query(plan))
    return Answer(result, [(f'active {match[1]}', f"with a row in {log}, {dates.start or 'the start'} up to {dates.end or 'now'} (not included)")], [plan])


def joined_then(text, catalog, inner):
    """"Users who signed up in March and purchased"."""
    match = re.fullmatch(r'((?:how many |list |show |count )?)(\w+) (?:who |that )?(?:signed up|joined|registered) (.+?) (?:and|who|that) (?:then |also |have |has )*(.+)', text, re.I)
    table = match and table_named(match[2], catalog)
    if not table:
        return None
    stamps = [c.name for c in catalog.tables[table].columns if tokens(c.name) & {'signup', 'joined', 'registered', 'created'}]
    if len(stamps) != 1:
        return None
    return ask('signed up', f'{table}.{stamps[0]}', inner(f'{match[1]}{match[2]} {match[3]} who {match[4]}'))


def table_named(noun, catalog):
    wanted = tokens(noun.casefold())
    found = [t for t in catalog.tables if tokens(t) == wanted]
    return found[0] if len(found) == 1 else None


def scalar(answer):
    """One number, with no grouping or list."""
    plan = answer.result.plan.composition
    return plan if answer.result.sql and plan and plan.measure and not plan.groupings and not plan.ranking else None


def combined(sql, parts, readings, labels, intent='aggregation'):
    tables = list(dict.fromkeys(t for p in parts for t in (p.entity, *[j.right_table for j in p.joins], *[e.entity for e in p.existence])))
    return Answer(SemanticResult(plan=QueryPlan(intent=intent, relevant_tables=tables), sql=sql), readings, parts, labels)


def value_of(plan):
    return f'({compile_query(plan)})'


def percentage(text, catalog, inner):
    match = re.fullmatch(LEAD + r'(?:what |which )?(?:percentage|percent|share|proportion|fraction|%) of (?:all |the |our |my )*(.+)', text, re.I)
    if not match:
        return None
    rest = match[1].split()
    for size in (3, 2, 1):
        if table := table_named(' '.join(rest[:size]), catalog):
            noun, condition = ' '.join(rest[:size]), ' '.join(rest[size:])
            break
    else:
        # "percentage of refunded orders" does not say what it is a share of.
        raise CoverageError('Say what the percentage is out of, such as "What percentage of orders were refunded?"')
    condition = re.sub(r'^(?:that |who |which )?(?:are|were|is|was)\s+(?!not\b)', '', condition, flags=re.I)
    if not condition:
        return None
    part, whole = inner(f'how many {noun} {condition}'), inner(f'how many {noun} are there')
    a, b = scalar(part), scalar(whole)
    if not a or not b:
        raise CoverageError(part.result.clarification or 'I could not count that share.')
    if a.entity != table or b.entity != table or a.measure.function != 'count':
        raise CoverageError(f'I could not count a share of {noun} that way.')
    if (a.filters or a.existence) and (own := [d for d in a.dates if d.field.table == table]):
        b = b.model_copy(update={'dates': own})  # Orders cancelled in 2026, out of the orders of 2026.
    sql = f'SELECT ROUND(100.0 * {value_of(a)} / NULLIF({value_of(b)}, 0), 2) AS percentage, {value_of(a)} AS matching, {value_of(b)} AS total'
    return combined(sql, [a, b], [*part.readings, ('percentage', f'out of all {phrase(table)}')], {'percentage': 'Percentage', 'matching': f'Matching {phrase(table)}', 'total': f'All {phrase(table)}'})


def per_each(text, catalog, inner):
    """An average for each of something, spread over all of them."""
    match = re.fullmatch(LEAD + r'(?:average|avg|mean) (?:number of |count of )?(.+?) (?:per|for each|for every) (.+)', text, re.I) \
        or re.fullmatch(r'(?:how many |how much |number of )(.+?) (?:per|for each|for every) (.+?) on average', text, re.I) \
        or re.fullmatch(r'(?:how many |how much )(.+?) (?:do|does|did) (?:the |our |an? )?(?:average|typical) (.+?) (?:have|has|make|place|spend|generate)', text, re.I)
    if not match:
        return None
    pieces = re.split(r'\s+(?=(?:in|during|from|since|before|after|last|this|for|where|over|under)\b)', match[2], maxsplit=1)
    unit, condition = pieces[0], (' ' + pieces[1] if len(pieces) > 1 else '')
    table = table_named(unit, catalog)
    if not table:
        return None
    what = match[1]
    counted = table_named(what, catalog)
    if not counted:
        ends = [t for t in catalog.tables if len(words(t)) > 1 and singular(words(t)[-1]) == singular(what.lower())]
        if len(ends) == 1:
            if any({'quantity', 'qty', 'units'} & set(words(c.name)) for c in catalog.tables[ends[0]].columns):
                raise CoverageError(f'"{what}" could mean rows of {phrase(ends[0])}, or the quantity in them. Say "average number of {phrase(ends[0])} per {singular(unit)}", or name the measure for the quantity.')
            what, counted = phrase(ends[0]), ends[0]
        elif re.search(r'\b(?:number|count) of\b|^\W*how many\b', text[:match.start(1)], re.I):
            raise CoverageError(f'I could not find what "{what}" counts. Use the name of a table.')
    top = inner(('how many ' if counted else 'total ') + what + condition)
    whole = inner(f'how many {unit} are there')
    a, b = scalar(top), scalar(whole)
    if a and a.entity == table and a.measure.function != 'count':
        return None  # An amount each one holds itself: a plain average.
    if a and table not in parent_tables(catalog, a.entity):
        raise CoverageError(f'{phrase(a.entity).capitalize()} are not recorded for each {singular(unit)}, so {what} cannot be spread over them.')
    if not a or not b or a.measure.function == 'average':
        raise CoverageError(top.result.clarification or f'I could not spread {what} over {unit}.')
    # A condition on the person limits both sides, so US revenue is spread over US users.
    b = b.model_copy(update={'filters': [f for f in a.filters if f.field.table == table]})
    shown = 'number_of_' + '_'.join(words(what)) if counted else 'total'
    sql = f'SELECT ROUND(1.0 * {value_of(a)} / NULLIF({value_of(b)}, 0), 4) AS average, {value_of(a)} AS {shown}, {value_of(b)} AS counted_over'
    plural = phrase(table)
    return combined(sql, [a, b], [*top.readings, (f'per {unit}', f'spread over all {plural}, including those with none')],
        {'average': f'Average per {singular(words(unit)[-1])}', shown: f'Total {what}', 'counted_over': f'Number of {plural}'})


WINDOW = rf'(?:(?:{MONTH})(?: 20\d{{2}})?|(?:last|this) (?:week|month|quarter|year)|q[1-4] 20\d{{2}}|20\d{{2}}|today|yesterday)'


def compare(text, catalog, inner):
    match = re.fullmatch(rf'(?:(compare) )?{LEAD}(.+?)(?: (?:in|for|from|during|between))? ({WINDOW}) (vs\.?|versus|compared (?:to|with)|against|and|to|with) (?:in )?({WINDOW})(.*)', text, re.I)
    if not match or not match[1] and match[4].lower() in ('and', 'to', 'with'):
        return None
    subject, first, second, rest = match[2], match[3], match[5], match[6]
    years = [re.search(r'\b20\d{2}\b', w) for w in (first, second)]
    if re.fullmatch(MONTH, first, re.I) and years[1]:
        first += ' ' + years[1][0]
    if re.fullmatch(MONTH, second, re.I) and years[0]:
        second += ' ' + years[0][0]
    if re.fullmatch(r'(?:number of )?(.+)', subject, re.I) and table_named(subject, catalog):
        subject = 'how many ' + subject
    answers = [inner(f'{subject}{"" if re.match("last|this|today|yester", w, re.I) else " in"} {w}{rest}') for w in (first, second)]
    plans = [scalar(a) for a in answers]
    if not all(plans):
        raise CoverageError(next(a.result.clarification or 'Compare one total or count at a time.' for a, p in zip(answers, plans) if not p))
    label = lambda w: "'" + w[:1].upper() + w[1:] + "'"
    sql = ' UNION ALL '.join(f'SELECT {label(w)} AS period, {value_of(p)} AS amount' for w, p in zip((first, second), plans))
    return combined(sql, plans, [r for a in answers for r in a.readings], {'period': 'Period', 'amount': subject.strip().removeprefix('how many ').capitalize()}, 'trend')


def growth(text, catalog, inner):
    match = re.fullmatch(LEAD + r'(?:(month|week|year|day)(?:[ -](?:over|on)[ -]\w+)|(monthly|weekly|yearly|daily)) (.+?) (?:growth|change)(?: rate)?', text, re.I)
    if match:
        grain, subject = match[1] or {'monthly': 'month', 'weekly': 'week', 'yearly': 'year', 'daily': 'day'}[match[2].lower()], match[3]
    else:
        match = re.fullmatch(LEAD + r'(.+?) (?:growth|change)(?: rate)? (?:(?:by|per|each) )?(month|week|year|day)(?:[ -](?:over|on|by)[ -]\w+)?', text, re.I)
        if not match:
            return None
        grain, subject = match[2], match[1]
    base = inner(f"{'count ' if table_named(subject, catalog) else ''}{subject} by {grain.lower()}")
    plan = base.result.plan.composition
    if not base.result.sql or not plan or len(plan.groupings) != 1:
        raise CoverageError(base.result.clarification or 'I could not work out that change over time.')
    sql = f'SELECT dimension AS period, amount, ROUND(100.0 * (amount - LAG(amount) OVER (ORDER BY dimension)) / NULLIF(LAG(amount) OVER (ORDER BY dimension), 0), 2) AS change_percent FROM ({renamed(plan)}) AS steps ORDER BY dimension'
    return combined(sql, [plan], [*base.readings, ('growth', f'change from the {grain.lower()} listed before it; the first and last may be incomplete')],
        {'period': grain.capitalize(), 'amount': subject.capitalize(), 'change_percent': 'Change %'}, 'trend')


def renamed(plan):
    """A grouped plan whose measure is called amount."""
    tree = sqlglot.parse_one(compile_query(plan), read='sqlite')
    tree.expressions[-1].set('alias', exp.to_identifier('amount'))
    return tree.sql(dialect='sqlite')


def latest(text, catalog, inner):
    match = re.fullmatch(LEAD + rf'(?:(last|latest|most recent|newest|first|earliest|oldest)(?: {N})?|{N} (last|latest|most recent|newest|first|earliest|oldest)) (.+)', text, re.I)
    if not match:
        return None
    which, count = (match[1] or match[4]).casefold(), match[2] or match[3]
    noun = match[5].split()
    if re.fullmatch(r'(?:day|week|month|quarter|year|hour)s?', noun[0], re.I):
        return None
    answer = inner('list ' + match[5])
    plan = answer.result.plan.composition
    if not answer.result.sql or not plan or plan.measure or plan.groupings or plan.ranking:
        return None
    from app.query_engine.compositional import date_field, ref
    stamp = date_field(catalog, plan.entity, match[5], plan.filters)
    keys = [c.name for c in catalog.tables[plan.entity].columns if c.primary_key]
    down = which not in ('first', 'earliest', 'oldest')
    single = singular(words(plan.entity)[-1])
    limit = NUMBER.get(count.casefold()) or int(count) if count else 1 if re.search(rf'\b{re.escape(single)}\b', match[5], re.I) else 10
    if not 1 <= limit <= 5000:
        raise CoverageError('Ask for between 1 and 5000 results.')
    from app.schemas.query import QueryFilter
    plan = plan.model_copy(update={'limit': limit, 'ranking': [QueryRanking(field=stamp, descending=down), *[QueryRanking(field=ref(plan.entity, k), descending=down) for k in keys]],
        'filters': [*plan.filters, QueryFilter(field=stamp, operator='not_null')]})
    result = SemanticResult(plan=answer.result.plan.model_copy(update={'composition': plan}), sql=compile_query(plan))
    return Answer(result, [*answer.readings, (which, f'by {stamp.table}.{stamp.column}')], [plan])


def verb_table(verb, catalog):
    """The table a verb is about: "ordered" is orders, "bought" is the one table of purchases."""
    from app.query_engine.relationships import _roots
    verb = verb.casefold()
    if verb in ('bought', 'buy', 'purchased', 'purchase'):
        found = [t for kind in BOUGHT for t in catalog.tables if tokens(t) == {kind}]
        return found[0] if len(found) == 1 or found and tokens(found[0]) == {'purchase'} else None
    if len(verb) < 5:
        return None
    found = [t for t in catalog.tables if len(tokens(t)) == 1 and (_roots({verb}) | {singular(verb)}) & tokens(t)]
    return found[0] if len(found) == 1 else None


COUNTS = [(r'more than once', 'gt', 1), (r'(?:at least|more than or equal to) once', 'gte', 1), (r'(?:exactly |only )?once', 'eq', 1), (r'(?:exactly |only )?twice', 'eq', 2), (r'more than twice', 'gt', 2), (r'at least twice', 'gte', 2)]
OPERATORS = {'more than': 'gt', 'over': 'gt', 'at least': 'gte', 'fewer than': 'lt', 'less than': 'lt', 'under': 'lt', 'at most': 'lte', 'exactly': 'eq', '': 'eq'}


def related(text, catalog, inner):
    """People described by what they did: who never ordered, with more than 3 orders."""
    amount = rf'(more than|over|at least|fewer than|less than|under|at most|exactly)'
    lead = r'(?:(how many|number of|count|list|show|which|what|who are the)(?: me)?(?: the| our)? )?'
    match = re.fullmatch(lead + rf'(.+?) (?:who |that |which )?(?:with|have|has|had|placed|made|having) {amount} {N} (.+)', text, re.I)
    if match:
        operator, count, what = OPERATORS[match[3].casefold()], NUMBER.get(match[4].casefold()) or int(match[4]), match[5]
        said = what.split()
        table = next((t for size in (3, 2, 1) for i in range(len(said)) if (t := table_named(' '.join(said[i:i + size]), catalog))), None)
        negated, tail = False, what
        if not table:
            return None
    else:
        match = re.fullmatch(lead + r'(.+?) (?:who |that |which )?(?:(?:have |has |had )?(never|not)|(?:did|do|does|have|has|had) (not|never))? ?(?:have |has |had )?(\w+)(?: (?:anything|something|a thing))?((?: (?:more than|at least|exactly|only|once|twice|or equal to|less than|\d+|times)\b)*)((?: (?:in|during|since|before|after|on|from|last|this|yesterday|today)\b.*)?)', text, re.I)
        if not match:
            return None
        table = verb_table(match[5], catalog)
        if not table or match[5].casefold() in (w for w in words(table)):
            return None
        negated, how_often, tail = bool(match[3] or match[4]), match[6].strip(), phrase(table) + match[7]
        operator = None
        if how_often:
            times = re.fullmatch(rf'(more than|at least|less than|exactly|only)? ?(\d+) times', how_often, re.I)
            known = next(((op, n) for pattern, op, n in COUNTS if re.fullmatch(pattern, how_often, re.I)), None)
            if times:
                known = OPERATORS.get((times[1] or '').casefold().replace('only', 'exactly'), 'eq'), int(times[2])
            if not known or negated:
                return None
            operator, count = known
    verb, who = (match[1] or 'list').casefold(), match[2]
    head = 'how many' if verb in ('how many', 'number of', 'count') else 'list'
    from app.query_engine.temporal import split_window
    if not any(table_named(' '.join(split_window(who)[0].split()[i:]), catalog) for i in range(3)) and not table_named(who.split()[0], catalog):
        return None
    answer = inner(f"{head} {who} {'without' if negated else 'with'} {tail}")
    plan = answer.result.plan.composition
    if not answer.result.sql or not plan or len(plan.existence) != 1:
        raise CoverageError(answer.result.clarification or f'I could not connect {who} to {phrase(table)}.')
    readings = [] if operator and match.re.pattern.count('placed') else [(match[5], f"{'no' if negated else 'a'} row in {table}")]
    if operator:
        related_to = plan.existence[0].model_copy(update={'count_operator': operator, 'count_value': count, 'negated': False})
        plan = plan.model_copy(update={'existence': [related_to]})
        if operator in ('lt', 'lte'):
            readings.append((f'{match[3]} {count}', f'includes {who} with none'))
        answer.result = SemanticResult(plan=answer.result.plan.model_copy(update={'composition': plan}), sql=compile_query(plan))
    return Answer(answer.result, [*answer.readings, *readings], [plan])


def _average_plan(what, inner):
    answer = inner('average ' + what)
    plan = answer.result.plan.composition
    return (answer, plan) if answer.result.sql and plan and plan.measure and plan.measure.function == 'average' and not plan.ranking else (answer, None)


def extreme(text, catalog, inner):
    match = re.fullmatch(LEAD + r'(max|maximum|min|minimum|highest|lowest|largest|smallest|biggest) (.+)', text, re.I)
    if not match:
        return None
    answer, plan = _average_plan(match[2], inner)
    if not plan:
        return None
    function = 'max' if match[1].casefold() in ('max', 'maximum', 'highest', 'largest', 'biggest') else 'min'
    plan = plan.model_copy(update={'measure': plan.measure.model_copy(update={'function': function})})
    return Answer(SemanticResult(plan=answer.result.plan.model_copy(update={'metric': function, 'composition': plan}), sql=compile_query(plan)), answer.readings, [plan])


def median(text, catalog, inner):
    match = re.fullmatch(LEAD + r'median (.+)', text, re.I)
    if not match:
        return None
    answer, plan = _average_plan(match[1], inner)
    if not plan or plan.groupings:
        raise CoverageError(answer.result.clarification or 'A median can be shown for everything at once, not yet for each group.')
    tree = sqlglot.parse_one(compile_query(plan), read='sqlite')
    column = field_sql(plan.measure.field)
    tree.set('expressions', [sqlglot.parse_one(f'{column} AS v', read='sqlite'), sqlglot.parse_one(f'ROW_NUMBER() OVER (ORDER BY {column}) AS place', read='sqlite'), sqlglot.parse_one('COUNT(*) OVER () AS n', read='sqlite')])
    tree = tree.where(f'{column} IS NOT NULL', dialect='sqlite')
    sql = f"SELECT AVG(v) AS median FROM ({tree.sql(dialect='sqlite')}) AS ordered WHERE place IN ((n + 1) / 2, (n + 2) / 2)"
    return combined(sql, [plan], answer.readings, {'median': f'Median {phrase(plan.measure.field.column)}'})


def listed_things(text, catalog, inner):
    """"How many countries" counts the different values of the one column with that name."""
    match = re.fullmatch(r'(?:how many|number of|count)(?: of)?(?: the)?(?: (?:different|distinct|unique))? (.+?)(?: (?:do we have|are there|are represented|exist|in total|in the data))?', text, re.I)
    if not match or table_named(match[1], catalog):
        return None
    wanted = tokens(match[1].casefold())
    found = [(t.name, c.name) for t in catalog.tables.values() for c in t.columns if tokens(c.name) == wanted and not is_identifier(c.name)]
    if len(found) != 1:
        if len(found) > 1:
            raise CoverageError(f"{match[1].capitalize()} are stored in several tables: {', '.join('.'.join(f) for f in found)}. Name the table.")
        return None
    table, column = found[0]
    return ask(match[1], f'different values of {table}.{column}', inner(f'how many distinct {phrase(column)} from {phrase(table)}'))


def stored_event(text, catalog, inner):
    """"How many purchases" when purchase is a stored value of one column."""
    match = re.fullmatch(r'(how many|number of|count)(?: of)?(?: the)? (\w+)(.*)', text, re.I)
    if not match or table_named(match[2], catalog):
        return None
    wanted = tokens(match[2].casefold())
    found = [(t, c, v) for t, columns in catalog.samples.items() for c, values in columns.items() for v in values if tokens(str(v).casefold()) == wanted]
    if len(found) != 1:
        return None
    table, column, value = found[0]
    return ask(match[2], f'{phrase(table)} with {column} = {value}', inner(f'{match[1]} {value} {phrase(table)}{match[3]}'))


def common_kind(text, catalog, inner):
    match = re.fullmatch(LEAD + r'(top \d+|(?:\d+ )?most (?:common|frequent|popular)) (.+?)', text, re.I)
    table = match and table_named(match[2], catalog)
    if not table:
        return None
    kinds = [c.name for c in catalog.tables[table].columns if tokens(c.name) & {'type', 'kind', 'category', 'name'} and (tokens(c.name) & tokens(table) or len(words(c.name)) == 1) and not is_identifier(c.name)]
    if len(kinds) != 1:
        return None
    lead = match[1] if 'most' in match[1].lower() else match[1] + ' most common'
    return ask(match[0], f'{table}.{kinds[0]}, by number of rows', inner(f'{lead.replace("top", "").strip()} {phrase(kinds[0])}'))


def no_value(text, catalog, inner):
    """"Orders with no status" means the status is empty, when status is a column and not a table."""
    match = re.fullmatch(r'(.+?) (?:with no|without(?: an?)?|with an? (?:empty|blank)|missing(?: an?)?) (\w+(?: \w+)?)', text, re.I)
    if not match or table_named(match[2], catalog) or re.search(r'\bmissing\b.*\bmissing\b', text):
        return None
    changed = f'{match[1]} missing {match[2]}'
    if changed.casefold() == text.casefold() and re.match(r'(?:how many|count|list|show)\b', text, re.I):
        return None
    if not re.match(r'(?:how many|number of|count|list|show|total|average)\b', changed, re.I):
        changed = 'list ' + changed
    return ask(f'no {match[2]}', f'{match[2]} is empty', inner(changed))


def bare_list(text, catalog, inner):
    match = re.fullmatch(r'(?:count )?((?:distinct|unique|different) .+)', text, re.I)
    if match and not text.casefold().startswith('count'):
        return ask(match[1], 'the number of them', inner('count ' + match[1]))
    return None


ELSEWHERE = [
    (r'\bwhy\b|\bwhat caused\b|\bwhat drove\b', 'investigations', 'Investigations compares two periods and shows which groups moved a number.'),
    (r'\b(?:retention|churn(?:ed|ing)?|activation|cohorts?)\b', 'product-analytics', 'Retention, churn and activation are worked out on Product Analytics, with their definitions.'),
    (r'\b(?:funnel|conversion|convert(?:ed|s)?|drop[- ]?off)\b', 'product-analytics', 'Conversion between steps is worked out by the funnel on Product Analytics.'),
    (r'\b(?:a/?b tests?|experiments? (?:win|won|result|significant)|significan(?:t|ce)|uplift|lift)\b', 'experimentation-lab', 'Experiment results are worked out in Experimentation Lab.'),
    (r'\b(?:predict|forecast|will (?:we|our|revenue|users))\b', None, 'Veyra reports what is in your data. It does not forecast.'),
]


def elsewhere(question):
    """The dashboard that already answers this kind of question, if there is one."""
    text = question.casefold()
    return next(((page, message) for pattern, page, message in ELSEWHERE if re.search(pattern, text)), None)


def is_greeting(question):
    return bool(re.fullmatch(r'\W*(?:hi|hello|hey|help|thanks|thank you|test|what can (?:i|you) (?:ask|do|answer)|what (?:do|can) you know|how does this work)(?: there| veyra| about)?\W*', question, re.I))


def span_question(question):
    return bool(re.search(r'\b(?:date range|time (?:range|period|span)|how far back|what (?:dates|period)|how (?:recent|old|fresh|up to date) is|latest data|data (?:start|end|begin|go))\b', question, re.I))


def data_span(catalog):
    """The first and last date of every table that has one clear date."""
    from app.query_engine.compositional import date_field, _quote
    rows = []
    for table in catalog.tables:
        try:
            stamp = date_field(catalog, table)
        except CoverageError:
            continue
        name = table.replace("'", "''")
        rows.append(f"SELECT '{name}' AS table_name, '{stamp.column}' AS date_column, MIN({field_sql(stamp)}) AS first_date, MAX({field_sql(stamp)}) AS last_date FROM {_quote(table)}")
    return ' UNION ALL '.join(rows) or None


BARE_MONTH = re.compile(rf'\b({MONTH})\b(?:\s+\d{{1,2}}(?:st|nd|rd|th)?\b)?', re.I)


def bare_months(question):
    """Months named without any year in the question."""
    if re.search(r'\b(?:19|20)\d{2}\b', question):
        return []
    return [m for m in BARE_MONTH.finditer(question) if m[1].casefold() != 'may' or re.search(r'\b(?:in|during|for|from|since|of|before|after|until|through|to|and|vs|versus)\s+$', question[:m.start()], re.I)]


def with_year(question, year):
    for match in reversed(bare_months(question)):
        question = f'{question[:match.end()]} {year}{question[match.end():]}'
    return question


def dated_columns(sql, catalog):
    """(table, column) for every date a query compares with a calendar date."""
    found = []
    tree = sqlglot.parse_one(sql, read='sqlite')
    for node in tree.find_all(exp.GTE, exp.GT, exp.LT, exp.LTE):
        value = node.expression.find(exp.Literal)
        column = node.this.find(exp.Column)
        if value is None or column is None or not re.match(r'\d{4}-\d{2}-\d{2}', str(value.this)):
            continue
        scope = node.find_ancestor(exp.Select)
        names = {t.alias_or_name: t.name for t in scope.find_all(exp.Table)}
        table = names.get(column.table) or next((t for t in names.values() if t in catalog.tables and column.name in {c.name for c in catalog.tables[t].columns}), None)
        if table in catalog.tables and (table, column.name) not in found:
            found.append((table, column.name))
    return found


def _content(text, catalog):
    """What a question is about: names in the data, stored values, numbers, years and months."""
    from app.query_engine.context import vocabulary
    found = {w for w in tokens(text.casefold()) if w in vocabulary(catalog) or w in MONTHS or re.search(r'\d', w)}
    return found | {str(NUMBER[w]) for w in words(text) if w in NUMBER}


FILLER = set('a an the of in on by for to me my our we i is are was were be do does did have has had how many much what which who whom where when show give get list tell find count number total sum average all there that this with and per each it its from at as please pls kindly thanks hi hey can could would you'.split())


# Words that decide which calculation is meant. Losing or swapping one changes the answer.
CONCEPTS = {
    'low': r'lowest|fewest|least(?<!at least)|bottom|smallest|worst|min(?:imum)?|cheapest|slowest',
    'high': r'highest|most(?<!at most)|top|largest|biggest|best|max(?:imum)?|greatest',
    'average': r'average|avg|mean|typical', 'median': r'median', 'share': r'percent(?:age)?|%|share|proportion|fraction|ratio|rate',
    'per': r'per|each|every', 'distinct': r'distinct|unique|different', 'change': r'growth|grow(?:n|ing)?|change|trend(?:ing)?|compared?|versus|vs',
    'more': r'more than|over|above|at least|exceed(?:s|ing)?|greater|>', 'fewer': r'fewer than|less than|under|below|at most|<', 'or': r'or', 'and': r'and',
    'not': r"not|no|never|nothing|none|without|except|excluding|exclude|other than|besides|apart from|\w+n['’]t",
    'repeat': r'once|twice|again|repeat(?:ed)?|times', 'first': r'first|earliest|oldest', 'last': r'latest|newest|recent',
}


def changed_meaning(question, draft, catalog):
    """(dropped, added, other) between a question and a rewording of it.

    Dropped: a name, value, number, period or kind of calculation that went missing.
    Added: one the person did not ask for. Other: remaining words that are simply gone,
    which may be harmless (please) or may matter (left-handed), so a person has to look.
    """
    before, after = _content(tidy(question), catalog), _content(tidy(draft), catalog)
    period = r'\b(?:today|yesterday|day|week|month|quarter|year|last|this|since|before|after|until)(?:s|ly)?\b'

    def signs(text):
        found = {name for name, pattern in CONCEPTS.items() if re.search(rf'(?<!\w)(?:{pattern})(?!\w)', text, re.I)}
        return found | {singular(m.casefold()) for m in re.findall(period, text, re.I)}
    one, two = signs(question), signs(draft)
    other = tokens(question.casefold()) - tokens(draft.casefold()) - FILLER
    return before - after - FILLER | one - two, after - before - FILLER | two - one, other


def starters(catalog):
    from app.query_engine.compositional import date_field, numeric_fields
    from app.query_engine.ranking import ADDITIVE
    groups_of = []
    busiest = sorted(catalog.tables.values(), key=lambda t: -len(t.foreign_keys))
    for table in busiest:
        name = phrase(table.name)
        amounts = [phrase(c.name) for c in numeric_fields(catalog, table.name) if tokens(c.name) & ADDITIVE]
        groups = [phrase(c) for c, values in catalog.samples.get(table.name, {}).items() if 1 < len(values) <= 30 and not is_identifier(c)]
        parents = [phrase(k.target_table) for k in table.foreign_keys]
        shared = [phrase(c) for k in table.foreign_keys for c, values in catalog.samples.get(k.target_table, {}).items() if 1 < len(values) <= 30 and not is_identifier(c)]
        options = []
        groups_of.append((not amounts, options))
        if amounts:
            total = 'Total' if amounts[0] == 'total' else f'Total {amounts[0]}'
            options += [f'{total} by {g}' for g in [*shared, *groups][:1]] + [f'Top 5 {p} by {amounts[0]}' for p in parents[:1]] + [f'{total} by month']
        try:
            date_field(catalog, table.name)
            options.append(f'{name.capitalize()} by month')
        except CoverageError:
            pass
        options += [f'How many {name} are there?'] + [f'{name.capitalize()} by {g}' for g in groups[:1]]
    # Tables holding money first; then one question from each table in turn.
    ranked = [options for _, options in sorted(groups_of, key=lambda g: g[0])][:6]
    order = [o[i] for i in range(6) for o in ranked if i < len(o)]
    found = []
    for option in [*dict.fromkeys([*(ranked[0][:2] if ranked else []), *order])][:24]:
        if plan_question(option, catalog).result.sql:
            found.append(option)
        if len(found) == 6:
            break
    return found
