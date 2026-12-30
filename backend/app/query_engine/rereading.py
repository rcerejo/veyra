"""How an answer read its question, in plain words, and what in the question it does not reflect.

The check here is made on the SQL that ran, and shares no code with the planners that wrote it. A
planner that misreads a question is sure of itself, so asking it again would find nothing.
"""
from datetime import date, timedelta
import re

import sqlglot
from sqlglot import exp

from app.query_engine import periods
from app.query_engine.naming import ABBREVIATIONS, is_date_name, phrase, singular, value_spans, words

# Words that carry no condition or measure of their own.
PLAIN = set('''a an the this that these those there here it its their them they he she who whom whose which what when where how why
    is are was were be been being am do does did done have has had having can could will would shall should may might must
    i we you me us my our your mine ours please show give tell list find get got gets see seen saw want need know look looked looks like display present report calculate compute work out
    in on at of for from to by with within during into onto over across through via under between among and or as so than then per each every all any both either but if while
    many much number count total sum overall altogether combined whole entire figure result data breakdown broken down split analysis
    s d re ve ll m t id hi hello hey ok okay just also ever still really actually currently now far such same different distinct unique individual separate various single
    come came coming place placed placing take took taken happen happened occur occurred make made receive received issue issued exist go went gone going turn put bring brought
    generate generated generating contain contained containing include included including appear appeared offer offered experience experienced add added raise raised open opened last lasted lasting serve served hold held use used
    long big large small kind type sort term one thing something anything anyone anybody someone somebody everything row record entry item list listed name named called detail date starting ending
    company business say said about around roughly dollars dollar euros pounds together along exactly only up against equal equals inclusive inclusively nonmissing belong belonging belongs relationship log'''.split())
# A follow-up also says what to do with the answer before.
COMMANDS = set('use instead switch change remove drop take keep back filter break start again now also add exclude include show without sort order rather actually over fresh'.split())
LEFT_OUT = r"\b(?:not|no|none|never|neither|nor|without|except|exclud\w+|other than|apart from|aside from|outside|ignoring|besides|non|remove)\b|n't\b"
MOST = r'\b(?:most|highest|biggest|largest|greatest|top|best|maximum|max|busiest|leading|strongest|latest|newest|longest|priciest)\b'
LEAST = r'\b(?:least|lowest|smallest|fewest|bottom|worst|minimum|min|quietest|weakest|earliest|oldest|cheapest|shortest)\b'
FALLING = 'declin\\w*|decreas\\w*|drop\\w*|fall\\w*|fell|los[st]\\w*|shr[aiu]nk\\w*|reduc\\w*|worse\\w*'
MONEY = {'amount', 'total', 'price', 'value', 'cost', 'revenue', 'spend', 'paid', 'balance', 'fee', 'salary', 'income', 'sales'}
NUMBERS = {w: n for n, w in enumerate('zero one two three four five six seven eight nine ten eleven twelve'.split())} | {'twenty': 20, 'thirty': 30, 'fifty': 50, 'hundred': 100}
SCALE = {'k': 1000, 'thousand': 1000, 'm': 1000000, 'million': 1000000}
UNIT = r'(?:day|week|month|quarter|year|hour)'
# Words whose meaning can be seen in the SQL: (words, what the SQL has to contain).
SHOWN = [
    (r'average|avg|mean|typical|typically', lambda s: s.has(exp.Avg, exp.Div)),
    (r'median', lambda s: 'ROW_NUMBER' in s.text or s.has(exp.Median)),
    (r'share|percentage|percent|proportion|fraction|rate|ratio|pct|part|%', lambda s: s.has(exp.Div)),
    (r'cumulative|cumulatively|running|accumulated', lambda s: s.has(exp.Window)),
    (r'day|daily|today|yesterday|week|weekly|weekday|month|monthly|quarter|quarterly|year|yearly|annual|annually|period|half|ytd|mtd|qtd|trend|january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|monday|tuesday|wednesday|thursday|friday|saturday|sunday|recently',
        lambda s: s.dated),
    (r'time|recent|latest|newest|earliest|oldest|last|past|previous|prior|preceding|current|first|second|third|fourth|before|after|since|until|till|end|start|beginning', lambda s: s.dated or s.has(exp.Order, exp.Min, exp.Max)),
    (r'growth|grow|grew|growing|grown|change|changed|changing|increase|increased|increasing|rise|rose|rising|gain|gained|improve|improved|decline|declined|declining|decrease|decreased|decreasing|drop|dropped|fall|fell|falling|lost|loss|differ|difference|fastest|slowest|contributed|better|worse',
        lambda s: s.has(exp.Sub, exp.Window)),
    (r'most|highest|biggest|largest|greatest|top|best|maximum|max|busiest|leading|strongest|longest|priciest|expensive|popular|common|frequent|least|lowest|smallest|fewest|bottom|worst|minimum|min|quietest|weakest|cheapest|shortest|rank|ranked|ranking|order|ordered|sorted',
        lambda s: s.has(exp.Order, exp.Max, exp.Min)),
    (r'more|less|fewer|greater|higher|lower|above|below|exceed|exceeding|exceeded|least|most|once|twice|repeat|repeatedly|again|returned|larger|bigger|smaller|longer|shorter|worth|cost',
        lambda s: s.has(exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Having, exp.Sub)),
    (r'versus|vs|compare|compared|comparison|comparing', lambda s: s.has(exp.Sub, exp.Group, exp.Window) or len(s.bounds) > 2),
    (r'heavier|lighter|older|younger|faster|slower|negative|positive|nonzero', lambda s: s.has(exp.GT, exp.GTE, exp.LT, exp.LTE, exp.NEQ)),
    (r'tie|break|breaking|ascending|descending|asc|desc', lambda s: s.has(exp.Order)),
    (r'gap|interval|delay|lag|wait|waits|waited|waiting|pass|passed|passes|elapse|elapsed|elapses|soon|quickly', lambda s: 'JULIANDAY(' in s.text),
    (r'consecutive|successive|next', lambda s: s.has(exp.Window, exp.GTE)),
    (r'null|missing|unknown|blank|empty|recorded|known', lambda s: s.has(exp.Is)),
    (r'worth|value|amount|money|dollar|cash|spent|paid|pay|earn|earned', lambda s: s.has(exp.Sum, exp.Avg, exp.Max, exp.Min)),
    (r'sell|sold|selling|bought|buy|purchase|purchased', lambda s: s.mentions('order|sale|sold|purchase|invoice|transaction|item')),
    (r'sign|signed|signup|joined|join|registered|register|enrolled|new', lambda s: s.mentions('sign|join|regist|enrol|creat|since|start')),
    (r'acquired', lambda s: s.mentions('acqui|channel|source')),
    (r'logged|log', lambda s: s.mentions('log')),
]


class Sql:
    """What can be seen in a query."""
    def __init__(self, text):
        self.text, self.tree = text, sqlglot.parse_one(text, read='sqlite')
        made = {c.alias_or_name for c in self.tree.find_all(exp.CTE)}
        self.tables = {t.name for t in self.tree.find_all(exp.Table)} - made
        self.values = [str(l.this) for l in self.tree.find_all(exp.Literal)]
        # Joining on an id says nothing about what was asked.
        joined = {id(c) for j in self.tree.find_all(exp.Join) if j.args.get('on') for c in j.args['on'].find_all(exp.Column)}
        self.columns = {c.name for c in self.tree.find_all(exp.Column) if id(c) not in joined}
        # "Origin zone" is named only by the link itself, origin_zone_id.
        self.links = {c.name for c in self.tree.find_all(exp.Column) if id(c) in joined}
        # Every bound put on a date: ('>=', '2026-01-01').
        self.bounds = {(sign, str(l.this)[:10]) for kind, sign in ((exp.GTE, '>='), (exp.GT, '>'), (exp.LT, '<'), (exp.LTE, '<=')) for c in self.tree.find_all(kind)
            for l in c.expression.find_all(exp.Literal) if re.match(r'\d{4}-\d{2}-\d{2}', str(l.this))}
        self.dated = bool(self.bounds) or bool(re.search(r'\bSTRFTIME\(|\bJULIANDAY\(|\bDATE\(', text))

    def has(self, *kinds):
        return self.tree.find(*kinds) is not None

    def mentions(self, pattern):
        return re.search(pattern, ' '.join([*self.tables, *self.columns, *self.values]).casefold()) is not None

    def negated(self):
        """Something is left out, beyond skipping empty cells."""
        for item in self.tree.find_all(exp.Not):
            inside = item.this.unnest()
            if not (isinstance(inside, exp.Is) and isinstance(inside.expression, exp.Null)):
                return True
        # "No region" keeps the empty cells, and "no orders" can be a count of zero.
        return self.has(exp.NEQ) or any(not isinstance(i.parent, exp.Not) for i in self.tree.find_all(exp.Is)) or any(str(getattr(e.expression, 'this', '')) == '0' for e in self.tree.find_all(exp.EQ))

    def direction(self):
        """Highest first (True), lowest first (False), or no ranking."""
        order = next((o for s in self.tree.find_all(exp.Select) if (o := s.args.get('order')) and s.args.get('limit')), None)
        return bool(order.expressions[0].args.get('desc')) if order else None


def stem(word):
    """Enough of a word to see that "refunded", "refunds" and "refund" are one."""
    word = ABBREVIATIONS.get(singular(word), singular(word))
    for end in ('ing', 'ed', 'er', 'ly', 'e', 'y'):
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[:-len(end)]
    return word


def doubts(question, text, readings=(), names=(), today=None, continued=False, metrics=()):
    """What the question says that the query does not show, one short sentence each.

    readings: the readings already shown with the answer. names: the definitions the answer used.
    metrics: the words for each measure in it.
    """
    sql, asked = Sql(text), re.sub(r'\s+', ' ', question.casefold().replace('\u2019', "'"))
    # "What did they spend" is what they paid. "Ad spend" is a measure of its own.
    asked = re.sub(r'(\b(?:did|do|does|we|they|who)\b.*)\bspend\b', r'\1spent', asked)
    said = [*sql.tables, *sql.columns, *sql.links, *[v for v in sql.values if not re.match(r'\d', v)], *names, *readings]
    known = {stem(w) for line in said for w in words(line.replace('_', ' '))}
    found, loose = [], []
    for word in re.findall(r"%|[a-z][a-z']*[a-z]|(?<!\d)\b[a-z]\b", re.sub(r'\b[qh][1-4]\b|\b\d[\w,.-]*', ' ', asked)):
        base = re.sub(r"'s?$|n't$", '', word)
        if stem(base) in known or {base, singular(base)} & (PLAIN | COMMANDS if continued else PLAIN) or re.fullmatch(LEFT_OUT, word) or base in NUMBERS or base in SCALE or word in loose:
            continue
        if not any(test(sql) for pattern, test in SHOWN if re.fullmatch(pattern, base) or re.fullmatch(pattern, singular(base))):
            loose.append(word)
    dropping = continued and re.search(r'\b(?:drop|remove|clear|ignore|without|forget)\b', asked)
    if loose and not dropping:
        found.append('Nothing in this answer stands for ' + ' or '.join(f'"{w}"' for w in loose[:3]) + '.')
    own = asked
    for name in sorted(names, key=len, reverse=True):
        own = re.sub(rf'(?<!\w){re.escape(name.casefold())}s?(?!\w)', ' ', own)  # The "no" of "no-show rate" leaves nothing out.
    if (no := re.search(LEFT_OUT, own)) and not (dropping and re.search(r'\bfilter\b', own)) and not sql.negated():
        found.append(f'The question says "{no[0]}", but nothing is left out here.')
    found += filter(None, [amounts(own, sql), numbers(own, sql, names, readings), sides(own, sql, today), ranked(own, sql), split(own, sql), turned(own, sql), apart(sql), partly(sql), total(own, sql), second(own, sql, metrics)])
    found += filter(None, [period(asked, sql, today), None if continued else measured(question.casefold(), sql, metrics, readings)])
    return found


def amounts(asked, sql):
    """How much, and how many, are different questions."""
    if re.search(r'\bhow much\b|\b(?:value|worth|amount) of\b', asked) and not sql.has(exp.Sum, exp.Avg, exp.Max, exp.Min, exp.Div):
        return 'The question asks for an amount, but this counts rows.'
    if m := re.search(r'\b(?:how many|number of|most|fewest|least(?! \d))\s+((?:\w+\s+){0,2}?\w+s)\b', asked):
        nouns = {stem(w) for w in words(m[1])}
        for add in sql.tree.find_all(exp.Sum, exp.Avg):
            inside, source = add.find(exp.Column), add.find_ancestor(exp.Select).args.get('from_') or add.find_ancestor(exp.Select).args.get('from')
            rows = {stem(w) for w in words(source.this.name)} if source and isinstance(source.this, exp.Table) else set()
            # "How many orders" is not the total of a column called order_total.
            if inside and set(words(inside.name)) & MONEY and not set(words(m[1])) & MONEY and rows & nouns and not ({stem(w) for w in words(inside.name)} - rows) & nouns:
                return f'The question asks how many, but this adds up {phrase(inside.name)}.'


def numbers(asked, sql, names, readings):
    shown = ' '.join([sql.text, *names, *readings])
    seen = {float(n) for n in re.findall(r'\d+(?:\.\d+)?', re.sub(r'(?<=\d),(?=\d)', '', shown))}
    # The day in "June 10, 2026" is part of a date, which the period shows.
    asked = re.sub(rf'\b({periods.MONTH})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b,?|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?={periods.MONTH}\b)', r'\1 ', asked)
    for m in re.finditer(rf'(?<![\w.-])[$\u20ac\u00a3]?(\d+(?:,\d{{3}})*(?:\.\d+)?)\s?(k|m|thousand|million)?\b(?!\s*-?{UNIT}|[-/]\d)', asked):
        value = float(m[1].replace(',', '')) * SCALE.get(m[2], 1)
        if value not in seen:
            return f'"{m[0].strip()}" is not used in this answer.'


def sides(asked, sql, today):
    """ "Before March" ends where March starts, and "after March" starts where it ends."""
    for m in re.finditer(r'\b(before|prior to|after|since)\s+(?:the (?:end|start) of\s+)?', asked):
        try:
            place = periods.point(asked[m.end():], today) if today else None
        except periods.PeriodError:
            continue
        if not place or place[2]:
            continue
        window, after = place[0], m[1] == 'after'
        if m[1] in ('before', 'prior to') and not {('<', window.start)} & sql.bounds or after and not {('>=', window.end), ('>', window.start)} & sql.bounds or m[1] == 'since' and ('>=', window.start) not in sql.bounds:
            return f'The question says "{asked[m.start():m.end() + place[1]].strip()}", but the dates used are different.'


def ranked(asked, sql):
    down, most, least = sql.direction(), re.search(MOST, asked), re.search(LEAST, asked)
    if re.search(rf'\b(?:{FALLING})\b', asked):
        return None  # The largest fall is the lowest change.
    if down is not None and bool(most) != bool(least) and bool(most) != down and not re.search(r'\bat (?:most|least)\b', asked):
        return f'The question asks for the {(most or least)[0]}, but this lists the {"highest" if down else "lowest"} first.'


DONE_BY = r'\b(?:placed|made|bought|ordered|submitted|created|raised|opened|booked|generated) by\b(?=(?: \w+)? \w+s\b)'


def split(asked, sql):
    """ "By region" and "each month" need one row for each. "Placed by customers" says whose."""
    asked = re.sub(DONE_BY, '', asked)
    if m := re.search(rf'\b(?:by|per|each|every|for each)\s+(?:calendar\s+)?({UNIT}s?|\w+)\b|\b(?:daily|weekly|monthly|quarterly|yearly|annual(?:ly)?)\b', asked):
        times = not m[1] or re.fullmatch(f'{UNIT}s?', m[1])
        if re.match(r'\s+average', asked[m.end():]):
            return None  # A monthly average is one figure.
        if sql.has(exp.Avg, exp.Max, exp.Min) and any(stem(m[1] or '') in {stem(w) for w in words(t)} for t in sql.tables):
            return None  # "Minutes per visit" is the average over the visits, and "highest total per order" the highest.
        if m[0].startswith('by ') and any(value_spans(v, m[1] or '') for v in sql.values):
            return None  # "Acquired by email" names a value.
        if not (re.search(r'\bSTRFTIME\(|\bDATE\(', sql.text) if times else sql.has(exp.Group, exp.Div, exp.Order, exp.Window)):
            return f'The question says "{m[0]}", but this is not split that way.'


def turned(asked, sql):
    """A value the question names is left out, though nothing in the question says so."""
    if re.search(LEFT_OUT + r"|\bbut\b|\bother\b|\belse\b|\brest\b|\bignore\b|\bdrop\b", asked):
        return None
    for item in [*sql.tree.find_all(exp.Not), *sql.tree.find_all(exp.NEQ)]:
        inside = item if isinstance(item, exp.NEQ) else item.this.unnest()
        if isinstance(inside, exp.Exists) or inside.find(exp.Select):
            continue
        for value in inside.find_all(exp.Literal):
            if value.is_string and value_spans(value.this, asked):
                return f'This leaves out {value.this}, and the question does not say to.'


def period(asked, sql, today):
    """The dates in the query are the ones the question names."""
    if today is None:
        return None
    try:
        named = periods.find(asked, today)
    except periods.PeriodError:
        return None
    starts, ends = {d for sign, d in sql.bounds if sign in ('>=', '>')}, {d for sign, d in sql.bounds if sign in ('<', '<=')}
    for item in named:
        window = item.window
        # These are counted from another period, not from today.
        if re.search(r'\bsame (?:\w+ )?$', asked[:item.start]) or item.back and len(named) > 1:
            continue
        if item.bare:
            if window.start and not any(d[5:] == window.start[5:] for d in starts | ends):
                return f'"{asked[item.start:item.end].strip()}" is not the period used.'
            continue
        # Two periods side by side are one stretch, so either end may be missing. Not both.
        fits = [window.start in starts | ends if window.start else None, window.end in ends | starts if window.end else None]
        if not (any(fits) if len(named) > 1 else all(f is not False for f in fits)):
            return f'"{asked[item.start:item.end].strip()}" is not the period used.'


def measured(asked, sql, metrics, readings):
    """Each measure is one the question names."""
    if re.search(r'\b(?:cheap|expensive|pric(?:ey|iest))', asked):
        asked += ' price cost'
    if re.search(r'\bspen[dt]\b', asked):
        asked += ' spend spent'
    if not sql.has(exp.Sum, exp.Avg):  # "Support tickets" are events of one kind.
        metrics = [[*called, *[v for v in sql.values if re.match(r'[a-zA-Z]', v)]] for called in metrics]
    said = {stem(w) for w in words(asked)} | {stem(w) for line in readings for w in words(line)}
    for called in metrics:
        name = {stem(w) for name in called for w in words(name)}
        if not (name - {stem(w) for w in PLAIN} or name) & said:  # A column can be called just "total".
            return f'The question does not mention {called[0].lower()}, which is what this measures.'


def day_before(day):
    return (date.fromisoformat(day) - timedelta(days=1)).isoformat()


def plain(item):
    """The condition inside brackets and COALESCE(..., 0), which only settle empty cells."""
    item = item.unnest()
    if isinstance(item, exp.Coalesce):
        return plain(item.this)
    if isinstance(item, exp.Binary) and 'JULIANDAY(' in item.sql(dialect='sqlite'):  # Compares two dates, times included.
        return item.transform(lambda n: n.expressions[0] if isinstance(n, exp.Anonymous) and n.name.upper() == 'JULIANDAY' else n)
    return item


SIGNS = {exp.GT: 'more than', exp.GTE: 'at least', exp.LT: 'less than', exp.LTE: 'at most'}


def condition(item):
    """One condition of a query in words. One that has no words here is shown as it is."""
    item = plain(item)
    negated = isinstance(item, exp.Not)
    inner = plain(item.this) if negated else item
    if isinstance(inner, exp.And) and not negated:
        dates, rest = {}, []
        for c in map(plain, inner.flatten()):
            if type(c) in (exp.GTE, exp.LT) and isinstance(c.this, exp.Column) and isinstance(c.expression, exp.Literal) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', c.expression.name):
                dates.setdefault(c.this.name, {})[type(c)] = c.expression.name
            else:
                rest.append(condition(c))
        for column, ends in dates.items():
            first, last = ends.get(exp.GTE), day_before(ends[exp.LT]) if exp.LT in ends else None
            rest.append(f'{phrase(column)} is ' + (first if first == last else ' '.join(filter(None, [f'from {first}' if first else '', f'to {last}' if first and last else f'up to {last}' if last else '']))))
        return ' and '.join(filter(None, rest))
    if isinstance(inner, exp.Is) and isinstance(inner.expression, exp.Null):
        return '' if negated else f'no {phrase(inner.this.name)} recorded'
    if isinstance(inner, (exp.Exists, exp.In)) and (sub := inner.find(exp.Select)):
        return ('without ' if negated else 'with ') + clause(sub, inside=True)
    if isinstance(inner, exp.In):
        return f"{phrase(inner.this.name)} is {'not ' if negated else ''}{' or '.join(v.name for v in inner.expressions)}"
    if isinstance(inner, exp.Or):
        said = ' or '.join(filter(None, (condition(c) for c in inner.flatten())))
        return f'not ({said})' if negated else said
    if isinstance(inner, exp.EQ) and isinstance(inner.this, exp.Column) and isinstance(inner.expression, exp.Column) and not negated:
        return ''  # The link between a row and the ones that belong to it.
    if isinstance(inner.this, exp.Column) and isinstance(inner.args.get('expression'), (exp.Literal, exp.Neg)):
        value = re.sub(r'(?<=\d)\.0$', '', inner.expression.sql(dialect='sqlite').strip("'"))
        if type(inner) in (exp.EQ, exp.NEQ):
            return f"{phrase(inner.this.name)} is {'not ' if negated != isinstance(inner, exp.NEQ) else ''}{value}"
        if type(inner) in SIGNS and not negated:
            if re.match(r'\d{4}-\d{2}-\d{2}', value):
                return f"{phrase(inner.this.name)} { {exp.GTE: 'from', exp.GT: 'after', exp.LT: 'before', exp.LTE: 'up to'}[type(inner)]} {value}"
            return f'{phrase(inner.this.name)} is {SIGNS[type(inner)]} {value}'
    return item.sql(dialect='sqlite')


def grain(item):
    """What a grouping by date is by."""
    text = item.sql(dialect='sqlite')
    return next((unit for mark, unit in (("'weekday", 'week'), ('-Q', 'quarter'), ("'%Y-%m'", 'month'), ("'%w'", 'weekday'), ("'%Y'", 'year')) if mark in text), 'day' if re.search(r'\bDATE\(', text) else re.sub(r' id$', '', phrase(item.find(exp.Column).name)))


def clause(select, inside=False):
    """What one SELECT works out: the measure, its rows, conditions, groups and order."""
    source = select.args.get('from_') or select.args.get('from')
    rows = phrase(source.this.name) if source and isinstance(source.this, exp.Table) else 'the step before'
    measures = []
    for item in select.expressions:
        inner = item.unalias()
        column = inner.find(exp.Column)
        if isinstance(inner, exp.Count):
            measures.append(f'the number of different {phrase(column.name)}' if inner.find(exp.Distinct) and column else f'the number of {rows}')
        elif type(inner) in (exp.Sum, exp.Avg, exp.Max, exp.Min) and column:
            measures.append({exp.Sum: 'total', exp.Avg: 'average', exp.Max: 'highest', exp.Min: 'lowest'}[type(inner)] + f' {phrase(column.name)} in {rows}')
    text = rows if inside else ' and '.join(dict.fromkeys(measures)) or f'a list of {rows}'
    if having := select.args.get('having'):
        test = having.this.unnest()
        text = f'{SIGNS[type(test)]} {test.expression.name} {rows}' if type(test) in SIGNS and isinstance(test.this, exp.Count) and isinstance(test.expression, exp.Literal) else f'{text} having {test.sql(dialect="sqlite")}'
    group = select.args.get('group')
    if group and not inside:
        keys = [select.expressions[int(k.name) - 1].unalias() if isinstance(k, exp.Literal) else k for k in group.expressions]
        text += ' for each ' + ' and '.join(grain(k) for k in keys if k.find(exp.Column))
    if (where := select.args.get('where')) and (said := condition(where.this)):
        text += f' ({said})' if inside else f', only {said}' if said.startswith('with') else f', only where {said}'
    limit = select.args.get('limit')
    if limit and int(limit.expression.name) <= 1000 and select.args.get('order') and not inside:
        n, key = int(limit.expression.name), select.args['order'].expressions[0]
        by = f' {phrase(key.this.name)}' if isinstance(key.this, exp.Column) and not group else ''
        dated = by and is_date_name(key.this.name)
        order = ('latest' if key.args.get('desc') else 'earliest') if dated else 'highest' if key.args.get('desc') else 'lowest'
        text += f", {'only the' if n == 1 else f'the {n} with the'} {order}{by}"
    return text


def describe(text):
    """The query in words, for an answer that has no plan to read them from."""
    tree = sqlglot.parse_one(text, read='sqlite')
    parts = [s.this for item in tree.expressions for s in item.find_all(exp.Subquery) if s.find_ancestor(exp.Select) is tree] or [c.this for c in tree.find_all(exp.CTE) if 'main' not in {t.db for t in c.find_all(exp.Table)}]
    parts = [p for p in parts if isinstance(p, exp.Select)]
    said = '; '.join(dict.fromkeys(clause(p) for p in parts)) or clause(tree)
    return ('Worked out from ' + said if parts else said[0].upper() + said[1:]) + '.'


def apart(sql):
    """Two values wanted in one cell. Nothing can match, so a count of zero would mean nothing."""
    for select in sql.tree.find_all(exp.Select):
        wanted = {}
        where = select.args.get('where')
        for item in (where.this.unnest().flatten() if where and isinstance(where.this.unnest(), exp.And) else ()):
            item = plain(item)
            column = item.this if isinstance(item, (exp.EQ, exp.In)) and isinstance(item.this, exp.Column) else None
            values = {l.name for l in ([item.expression] if isinstance(item, exp.EQ) else item.expressions) if isinstance(l, exp.Literal)} if column else set()
            if values:
                if (before := wanted.get(column.sql())) and not before & values:
                    return f'No one row is both {" or ".join(sorted(before))} and {" or ".join(sorted(values))}, so this finds nothing.'
                wanted[column.sql()] = values


def partly(sql):
    """A share whose period limits the part but not the whole."""
    parts = [s.this for item in sql.tree.expressions for s in item.find_all(exp.Subquery) if isinstance(s.this, exp.Select)]
    def own(select):
        where = select.args.get('where')
        source = select.args.get('from_') or select.args.get('from')
        return source.this.name, len(list(plain(where.this).flatten())) if where else 0, {l.name for l in where.find_all(exp.Literal) if re.match(r'\d{4}-\d{2}-\d{2}', l.name) and l.find_ancestor(exp.Select) is select} if where else set()
    seen = [own(p) for p in parts]
    if sql.has(exp.Div) and any(a[0] == b[0] and a[2] and not b[2] and a[1] > 2 for a in seen for b in seen):
        return 'The period is applied to one part of this figure and not to the other.'


def total(asked, sql):
    """ "How many" with nothing to split by is one figure."""
    outer = sql.tree
    said = re.sub(DONE_BY, '', asked)
    if re.match(r'\W*how (?:many|much)\b', asked) and outer.args.get('group') and not re.search(rf'\b(?:by|per|each|every|across|which|daily|weekly|monthly|quarterly|yearly|trend|over time|and)\b', said):
        return 'The question asks for one figure, but this gives one row for each.'


def second(asked, sql, metrics):
    """ "Total orders and total revenue" asks for two figures."""
    named = re.findall(r'\b(?:total|average|number of)\s+(\w+)', asked)
    if len(metrics) == 1 and len(set(named)) > 1 and re.search(r'\band\s+(?:the |our )?(?:total|average|number of)\b', asked) and len({a.sql() for a in sql.tree.find_all(exp.AggFunc)}) < 2:
        return f'The question names {len(set(named))} measures, but this gives one.'
