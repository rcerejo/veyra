"""Reading a question into an analysis plan, using the workspace's definitions.

Each recognized phrase is taken out of the text. Whatever is left must be ordinary filler; any
other word means part of the question was not understood, and then nothing is answered. A
follow-up question goes through the same reading and then edits the plan of the answer before.
"""
from datetime import date
import re
from types import SimpleNamespace

from app.query_engine import periods
from app.query_engine.elapsed import check_period, purchase_words, read_elapsed
from app.query_engine.together import crossed, missed, read_together
from app.query_engine.contracts import DefinitionError, Definitions, counted_table, date_place, key, numeric, reach, route
from app.query_engine.naming import is_date_name, is_identifier, phrase, singular, value_spans, words
from app.query_engine.periods import NUMBERS, PeriodError
from app.schemas.analysis import Analysis, Filter, Metric, Rank, Related, Split, Threshold

GONE = '\ue000'
AUXILIARY = set('was were is are be been being have has had having did do does who that which our the a an'.split())
FILLER = AUXILIARY | set('''what how much many i we us you my me please can could show give tell list find get see want need know display present look
    in on at of for from to by per with within during over across through via and or as so there their its it all total overall sum number count amount value values figure figures
    whole combined each every generate generated generates generating make made earn earned experience experienced saw seen appear appears appeared bring brought came come coming comes sell sold achieve achieved reach reached
    acquired located based living customer's company business report analysis data breakdown broken down split trend up go went gone going any ever just gets got then than ok okay hey hi still something anything money cash dollars pounds euros exactly
    compared compare comparison versus vs against relative change changed changes result results look looks like both between issued s i'd id'''.split())
FOLLOWING = FILLER | set('''break that those them these this same now actually instead again also too only just use using switch what about let let's lets one ones thing filter filters
    make keep but and or then if rather view further does would turn into set put add include including back more detail out back sort order sorted ordered ascending descending'''.split())
RESET = r'\b(?:start(?:ing)? over|start again|new question|new topic|different question|forget (?:that|it|all that|everything)|reset|clear (?:that|everything))\b'
FOLLOWS = (r'^\W*(?:and|but|or|then|so|ok|okay|now|only|just|with|without|except|excluding|exclude|remove|drop|add|include|use|switch|make|by|per|compare|break|split|actually|instead|what about|how about|same|also|for|in|not|no|sort|order|rank|which (?:one|of))\b'
           r'|\b(?:now|also|actually|instead|again|same|further|what about|how about|what if)\b|\b(?:it|them|those|these|this|that)\b(?=\s*(?:$|[?.!,]|by|for|with|to|in|against|results?|numbers?|figures?|down|into|as|over|per|compare|look|change))|\b(?:break|split|compare|show|do|make|sort|was|is|were|are|does|did|of)\s+(?:it|that|them|those|these|this)\b')
CAUSE = r'\bwhy\b|\bwhat(?: has| have| is)?\s+(?:caus|driv|drove|led|made|explain|behind|contributed to the)\w*|\bcaus(?:e|ed|es|ing)\b|\breasons? (?:for|behind|why)\b|\bbecause\b|\b(?:due|thanks|owing) to\b|\b(?:effect|impact) of\b|\bresult of\b'
FUTURE = r'\b(?:will|forecast\w*|predict\w*|project(?:ed|ion|ions)|going to|expect(?:ed)?|next (?:day|week|month|quarter|year)|tomorrow)\b'
ADVICE = r'\bshould (?:we|i)\b|\brecommend\w*\b|\bwhat (?:can|could) (?:we|i) do\b|\bhow (?:can|could|do) (?:we|i) (?:improve|increase|reduce|grow|fix|boost)\b'
UP = 'grew|grow|grows|growing|growth|grown|increase|increased|increases|increasing|gain|gained|gains|rise|rose|risen|rising|improve|improved|improvement'
DOWN = 'decline|declined|declines|declining|decrease|decreased|decreases|decreasing|drop|dropped|drops|fall|fell|fallen|falling|shrank|shrink|loss|lost ground|reduction'
HIGH, LOW = 'busiest|most|highest|biggest|largest|greatest|top|best|strongest|leading|maximum|max', 'quietest|least|lowest|smallest|fewest|bottom|worst|weakest|minimum|min'
FAST = 'fastest|quickest|slowest'
# "Is revenue up this month?", but not "are signed up" or "is broken down by".
HIGHER = r'\b(?:is|are|was|were)\b[^?]*?\s(?<!broken )(?<!break )(?<!split )(?<!signed )(?<!sign )(?<!set )(?<!added )(?<!grouped )(?:up|down)\b(?=\s*(?:this|last|in|on|from|since|versus|vs|against|compared|over|year|month|week|quarter|or|\?|$))'
OVER, UNDER = 'more than|longer than|greater than|higher than|larger than|over|above|exceeding|exceeds|exceed|exceeded|at least|no less than|no fewer than|minimum of', 'less than|shorter than|fewer than|lower than|smaller than|under|below|at most|no more than|up to|maximum of'
NOT = r'(?:\bnot|\bexcept(?: for)?|\bexclud(?:e|ing|es)|\bwithout|\bother than|\boutside(?: of)?|\bapart from|\baside from|\bbesides|\bremov(?:e|ing)|\bleav(?:e|ing) out|\bignor(?:e|ing)|\bdrop(?:ping)?|\bnon|\bneither|\bnor)'
GRAINS = {'daily': 'day', 'weekly': 'week', 'monthly': 'month', 'quarterly': 'quarter', 'yearly': 'year', 'annual': 'year', 'annually': 'year'}
SIGNED = r"\b(?:signed[ -]?up|sign(?:s|ing)?[ -]?up|joined|registered|enrolled)\b"
BOUGHT = r'\b(?:bought|buy|purchased|purchase|ordered)\b(?:\s+(?:something|anything))?'
# Someone doing something is not the date they were added to the database.
ACTIVITY = r'\b(?:see|saw|seen|came|come|comes|coming|visit(?:ed|ing)?|return(?:ed|ing)?|show(?:ed)? up|serve[ds]?|treat(?:ed)?|bought|buy|purchased?|order(?:ed)?|spen[dt]|used?|active|appear(?:ed)?|had|paid|pay)\b'
# "Orders placed in 2025", "visits that took place in May": the date belongs to the thing just named.
DATED = r"(?:(?:that|which|who|we|were|was|are|had|have|been|being|got)\s+)*(\w+(?:ed|en)|took place|made|sent|paid|dated|sold|bought|came in|going out|went out)?\s*(?:back\s+)?(?:in|on|during|from|within|of|for|over|between|since|before|after)?(?:\s+the)?"
PLACED = r'\b(?:placed|place|received?|issued?|raised?|open(?:ed)?|filed?|submit(?:ted)?|created?|process(?:ed)?|record(?:ed)?|logged|happened|occurred|did|get|got|took place|submitted|given|paid out|for|items?)\b'
# For people or things with no date but the one they were added on, only empty verbs may be passed over.
ADDED = r'\b(?:did|get|got|for|received|created|recorded|add(?:ed)?)\b'
HOLDING = r'\b(?:contain(?:ed|s|ing)?|includ(?:e|ed|es|ing)|featur(?:e|ed|es|ing)|with|had|have|has)\b'
EXTREME = {'max': 'largest|biggest|highest|maximum|max|greatest', 'min': 'smallest|lowest|minimum|min', 'average': 'average|avg|mean', 'median': 'median'}


class Unread(Exception):
    """The question was not understood completely, or asks for something this data cannot show."""
    def __init__(self, message, kind='unclear', options=(), unknown=()):
        super().__init__(message)
        self.kind, self.options, self.unknown = kind, list(options), list(unknown)


def flat(text):
    """Lowercase, plain quotes and spelled-out contractions; the same length for both copies."""
    text = text.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"').replace('–', '-').replace('—', '-')
    for short, long in ((r"\b(what|who|where|how|when|that|there|it)'s\b", r'\1 is'), (r"\b(\w+)n't\b", lambda m: {'ca': 'can', 'wo': 'will', 'sha': 'shall'}.get(m[1].lower(), m[1]) + ' not'), (r"\b(\w+)'re\b", r'\1 are'), (r"\b(\w+)'ve\b", r'\1 have')):
        text = re.sub(short, long, text, flags=re.I)
    text = ''.join(c if ord(c) < 0x2190 else ' ' for c in text)
    return text, ''.join(c.lower() if len(c.lower()) == 1 else c for c in text)


def amount(number, scale):
    value = float(number.replace(',', '')) * {'k': 1e3, 'm': 1e6, 'thousand': 1e3, 'million': 1e6}.get((scale or '').strip(), 1)
    return int(value) if value == int(value) else value


class Reader:
    def __init__(self, question, catalog, definitions, today, previous=None, years=None):
        self.asked = question
        self.original, self.text = flat(question)
        self.catalog, self.today, self.previous = catalog, today, previous
        self.elapsed = self.longest = None
        self.known = Definitions(definitions.metrics.values(), definitions.dimensions, definitions.segments, previous.local if previous else ())
        self.years = years or (lambda place, bare: [])
        self.readings, self.local, self.filters, self.dropped = [], {}, [], []
        self.splits, self.related, self.windows, self.limits = [], [], [], []
        self.grain = self.rank = self.threshold = self.compare_as = self.compare_unit = self.show = self.average = self.moved = None
        self.deeds, self.sure, self.frequent = [], False, False
        self.within, self.taken, self.groups_of, self.subject = None, [], None, None
        self.reset = self.follows = self.defined = False
        self.whole_text = self.text

    # ---------------------------------------------------------------- text

    def take(self, start, end):
        self.text = self.text[:start] + GONE * (end - start) + self.text[end:]

    def grab(self, pattern):
        """Take the first match out of the text and return it."""
        found = re.search(pattern, self.text)
        if found:
            self.take(*found.span())
        return found

    def left(self):
        text = self.text
        filler = FOLLOWING if self.follows else FILLER
        if any(str(v).casefold() == 'us' for columns in self.catalog.samples.values() for stored in columns.values() for v in stored):
            filler = filler - {'us'}  # "revenue for us" may mean the company or the country.
        return list(dict.fromkeys(w for w in re.findall(r"[^\W_](?:[\w']*\w)?", text) if w not in filler))

    def tokens(self):
        return [(singular(m[0]), m.start(), m.end()) for m in re.finditer(r'[a-z0-9]+', self.text)]

    def phrases(self, wanted, loose=False):
        """Where these phrases stand, longest first: [(owner, start, end)]. Overlaps of one owner join up."""
        tokens = self.tokens()
        found = []
        for text, owner in wanted:
            parts = [w for w in key(text) if not (loose and w in AUXILIARY)]
            for i in range(len(tokens)):
                j, end = i, None
                for n, part in enumerate(parts):
                    while loose and n and j < len(tokens) and tokens[j][0] != part and self.text[tokens[j][1]:tokens[j][2]] in AUXILIARY:
                        j += 1
                    if j >= len(tokens) or tokens[j][0] != part or n and re.search(r'[.?!;:]|' + GONE, self.text[end:tokens[j][1]]):
                        break
                    end = tokens[j][2]
                    j += 1
                else:
                    if parts:
                        found.append((len(parts), tokens[i][1], end, owner))
        found.sort(key=lambda f: (-f[0], f[1]))
        kept = []
        for size, start, end, owner in found:
            clash = [k for k in kept if start < k[2] and k[1] < end]
            if not clash:
                kept.append([owner, start, end])
            elif len(clash) == 1 and clash[0][0] == owner:
                clash[0][1:] = [min(start, clash[0][1]), max(end, clash[0][2])]
        return sorted(((o, s, e) for o, s, e in kept), key=lambda k: k[1])

    # ---------------------------------------------------------------- names in this workspace

    def dimension_names(self):
        """Every phrase that names a way to split: (phrase, Split)."""
        names, seen = [], set()
        for d in self.known.dimensions:
            split = Split(name=d.name, columns=d.columns)
            names += [(p, split) for p in (d.name, *d.also_called)]
            seen |= {key(p) for p in (d.name, *d.also_called)}
        stored = {}
        for table in self.catalog.tables.values():
            linked = {k.column for k in table.foreign_keys}
            for c in table.columns:
                if not (is_identifier(c.name) or is_date_name(c.name) or c.primary_key or c.name in linked or numeric(c) or 'name' in words(c.name)):
                    stored.setdefault(key(c.name), []).append(f'{table.name}.{c.name}')
        for k, places in stored.items():
            if k not in seen:
                column = places[0].split('.', 1)[1]
                split = next((Split(name=d.name, columns=d.columns) for d in self.known.dimensions if set(places) <= set(d.columns)), None) or Split(name=phrase(column).capitalize(), columns=places)
                names.append((phrase(column), split))
        for table in self.catalog.tables.values():
            k = key(table.name)
            label = [c.name for c in table.columns if {'name', 'title'} & set(words(c.name)) and set(key(c.name)) - {'name', 'title'} <= set(k)]
            keys = [c.name for c in table.columns if c.primary_key]
            if k not in seen and (len(label) == 1 or len(keys) == 1):
                names.append((phrase(table.name), Split(name=' '.join(k).capitalize(), columns=[f'{table.name}.{label[0] if len(label) == 1 else keys[0]}'])))
        return names

    def kinds_counted(self):
        """ "How many product categories do we have" counts the categories, not the products."""
        if self.metrics or not (m := re.match(r'\W*(?:please )?(?:how many|(?:what is |show )?(?:the )?(?:number|count) of)\s+(?:(?:different|distinct|unique|our|the|all)\s+)*', self.text)):
            return
        tables = self.phrases(self.table_names())
        kinds = [(s, a, b) for s, a, b in self.phrases([(p, s) for p, s in self.dimension_names()]) if not self.owner_of(s)]
        if not kinds:
            return
        split, start, end = kinds[0]
        word, between = self.text[start:end].split()[-1], self.text[m.end():start]
        owners = [t for t, a, b in tables if a == m.end() and not self.text[b:start].strip()]
        if singular(word) == word or between.strip() and not owners:
            return
        rest = re.findall(r'\w+', self.text[end:])
        if set(rest) - FILLER - {'offer', 'serve', 'cover', 'exist', 'operate'}:
            if owners:
                self.defined = True
                raise Unread(f'"{self.original[m.end():end]}" asks how many different {word} there are, and I did not understand the rest of the condition. Ask for the {word} alone, or for a measure by {split.name.lower()}.')
            return
        places = [c for c in split.columns if not owners or c.split('.')[0] in owners]
        if len(places) != 1:
            return
        table, column = places[0].split('.')
        self.metrics = [self.make(Metric(id=f'kinds:{places[0]}', name=f'Number of different {word}', kind='count_distinct', table=table, column=column, description=f'Different values of {phrase(column)} in {phrase(table)}. Empty values are not counted.'))]
        self.sure = True
        self.take(m.start(), end)
        self.grab(r'\b(?:offer|serve|cover|exist|operate)\b')

    def extreme(self):
        """ "The highest order total", "our largest refund": one row's own amount, not a ranking."""
        if self.metrics or self.previous and re.search(FOLLOWS, self.whole_text):
            return
        lead = rf"(?:\W|{GONE}|\b(?:what|which|s|is|was|were|are|has|been|show|give|tell|find|me|us|the|our|how|much|big|large|single|ever|please)\b)*"
        m = re.match(rf"{lead}\b({'|'.join(EXTREME.values())})\b[\s{GONE}]+(?:single[\s{GONE}]+)?", self.text)
        if not m or self.limits or re.search(r'\b(?:by|per|each|every)\b', self.text[m.end():]):
            return
        kind = next(k for k, v in EXTREME.items() if m[1] in v.split('|'))
        columns = [(phrase(c), (t, c)) for t in self.catalog.tables for c in self.number_columns(t)]
        found = [((t, c), a, b) for (t, c), a, b in self.phrases(columns) if a == m.end()]
        if not found and kind in ('max', 'min'):
            for table, a, b in self.phrases(self.table_names()):
                money = [c for c in self.number_columns(table) if {'amount', 'total', 'value'} & set(words(c))]
                if a == m.end() and len(money) == 1 and self.catalog.tables[table].foreign_keys and singular(self.text[a:b].split()[-1]) == self.text[a:b].split()[-1]:
                    found = [((table, money[0]), a, b)]
        if len(found) != 1 or len({t for _, (t, c) in columns if c == found[0][0][1]}) != 1:
            return
        (table, column), start, end = found[0]
        noun, title = phrase(column), {'max': 'Highest', 'min': 'Lowest', 'average': 'Average', 'median': 'Median'}[kind]
        money = {'amount', 'total', 'price', 'revenue', 'spend', 'cost'} & set(key(column))
        self.metrics = [self.make(Metric(id=f'{kind}:{table}.{column}', name=f'{title} {noun}', kind=kind, table=table, column=column, date=self.date_of(table), unit='currency' if money else 'number', description=f'{title} {noun} of one row of {phrase(table)}, whatever its status.' if 'status' in {c.name for c in self.catalog.tables[table].columns} else f'{title} {noun} of one row of {phrase(table)}.'))]
        self.take(m.start(1), end)
        self.grab(r'\bwe (?:have )?(?:ever )?(?:paid|made|gave|given|had|received|issued)\b')
        self.sure = True

    def table_names(self):
        """Every table by its name, and by its last word when only one table ends in it."""
        whole = {key(t): t for t in self.catalog.tables}
        ends = {}
        for t in self.catalog.tables:
            ends.setdefault(key(t)[-1:], []).append(t)
        return [(phrase(t), t) for t in self.catalog.tables] + [(phrase(t).split()[-1], t) for k, (t, *more) in ends.items() if not more and k not in whole and len(key(t)) > 1]

    def owner_of(self, split):
        """The table a split lists things of, such as customers for "by customer"."""
        table = split.columns[0].split('.')[0]
        return table if len(split.columns) == 1 and set(key(split.name)) == set(key(table)) else None

    def values(self):
        """Stored values named in the text: (value, columns, name, start, end)."""
        shared = {place: d for d in self.known.dimensions for place in d.columns}
        found = {}
        for table, columns in self.catalog.samples.items():
            for column, stored in columns.items():
                place = f'{table}.{column}'
                dimension = shared.get(place)
                for value in stored:
                    bound = self.catalog.bindings.get(str(value).casefold())
                    if bound and bound != (table, column):
                        continue
                    kind = {'type', 'kind', 'event', 'action'} & set(words(column))
                    spans = value_spans(value, self.text, self.original) or (value_spans(f'{value}s', self.text, self.original) if kind and isinstance(value, str) else [])
                    if not spans and kind and isinstance(value, str) and re.fullmatch(r'[a-z]+(?:_[a-z]+)+', value):
                        verb, *rest = value.split('_')  # "viewed a product" and "product views" are the stored "view_product".
                        noun = r'[ _-]+(?:(?:a|an|the|our|their|to)[ _-]+)*'.join(re.escape(w) for w in rest if w not in ('to', 'a', 'the'))
                        stem = verb.removesuffix('e') if len(verb) > 3 else verb
                        spans = [f.span() for f in re.finditer(rf'\b{stem}(?:e|es|s|ed|ing|{stem[-1]}ed|{stem[-1]}ing)?\s+(?:(?:a|an|the|our|their|any|something|items?|products?|to)\s+)*{noun}s?\b|\b{noun}\s+{stem}(?:e|es|s|ings?)?\b', self.whole_text) if len(rest) > 0 and noun]
                        self.deeds += spans
                    if not spans and isinstance(value, str) and (m := re.fullmatch(r'([a-z]{2,})(in|out|off)', value.casefold())):
                        stem, way = m.groups()  # "logged in" is the stored "login".
                        spans = [f.span() for f in re.finditer(rf'\b{stem}(?:{stem[-1]})?(?:ed|s|ing)?[ -]{way}\b', self.whole_text)]
                        self.deeds += spans
                    for start, end in spans:
                        if GONE in self.text[start:end] and (start, end) not in self.deeds:
                            continue
                        owner = (dimension.name, tuple(dimension.columns)) if dimension else (phrase(column).capitalize(), (place,))
                        found.setdefault((start, end), {}).setdefault(owner, value)
        spans = [s for s in found if not any(o != s and o[0] <= s[0] and s[1] <= o[1] for o in found)]
        return [(s, e, found[s, e]) for s, e in sorted(spans)]

    # ---------------------------------------------------------------- the steps of a reading

    def refuse(self):
        text = self.text
        concerns = self.previous or self.metrics
        if not concerns:
            return
        if re.search(CAUSE, text) and not re.search(r'\bwhat contributed\b', text):
            name = self.name(self.metrics or self.previous.metrics)
            raise Unread(f'The data shows what happened to {name}, not why. A cause cannot be proved from these tables. I can show where a change is concentrated, by comparing two periods for each group.', 'unsupported', self.where_it_changed())
        if re.search(FUTURE, text):
            raise Unread('Veyra answers from stored data and does not forecast or guess future figures. Ask about a period that has already happened.', 'unsupported')
        if re.search(ADVICE, text):
            raise Unread('Veyra reports what the data shows and does not give recommendations. Ask for the figures that would inform the decision.', 'unsupported')

    def where_it_changed(self):
        """Breakdowns that can be asked instead of a cause."""
        metric = (self.metrics or self.previous.metrics)[0]
        if metric not in self.known.metrics:
            return []
        window, before = (self.previous.window, self.previous.compare) if self.previous else (None, None)
        if not (window and window.label):
            return []
        names = [d.name.lower() for d in self.known.dimensions if self.fits(metric, d.columns)][:3]
        spoken = window.label if window.label[:4] in ('last', 'this') else window.label
        return [f"{self.known[metric].name} by {n} {spoken} vs {before.label if before and before.label else 'the previous period'}" for n in names]

    def fits(self, metric, columns):
        try:
            return all(reach(self.catalog, self.known[p].table, columns) for p in self.known.parts(metric))
        except DefinitionError:
            return False

    def name(self, metrics):
        return ' and '.join(self.known[m].name.lower() if m in self.known.metrics else self.local.get(m, self.known.local.get(m)).name.lower() for m in metrics)

    def find_metrics(self):
        wanted = [(p, m.id) for m in self.known.metrics.values() for p in (m.name, *m.also_called)]
        self.spans = self.phrases(wanted, loose=True)
        self.metrics = list(dict.fromkeys(m for m, _, _ in self.spans))

    def find_metrics_only(self):
        """Where defined names stand in the original question."""
        self.find_metrics()
        same = len(self.original) == len(self.asked)
        return [(s, e) for _, s, e in self.spans] + purchase_words(self) if same else []

    def metric_words(self):
        for m, start, end in self.spans:
            self.take(start, end)
        if not self.metrics:
            return
        first = self.known[self.metrics[0]]
        if first.unit == 'currency' and re.search(rf'\bhow many\s+(?:\w+\s+)?{GONE}', self.text):
            raise Unread(f'{first.name} is an amount of money, so it cannot be counted. Ask "how much", or say what to count, such as orders.')
        if first.unit in ('percent',):
            self.grab(r'\bwhat (?:percentage|percent|share|proportion|fraction|%) of\b')

    def combine(self):
        """Two metrics joined into one: "the difference between A and B", "A per B"."""
        if len(self.metrics) != 2:
            return
        a, b = (self.known[m] for m in self.metrics)
        between = self.text[self.spans[0][2]:self.spans[1][1]] if self.spans[0][0] != self.spans[1][0] else ''
        if a.unit == b.unit and re.search(r'\b(?:difference|gap)\b', self.text):
            self.grab(r'\b(?:difference|gap) between\b|\b(?:difference|gap)\b')
            made = Metric(id=f'diff:{a.id}-{b.id}', name=f'{a.name} less {b.name.lower()}', kind='difference', of=a.id, minus=b.id, unit=a.unit, description=f'{a.name} less {b.name.lower()}.')
            self.local[made.id] = made
            self.metrics = [made.id, a.id, b.id]
        elif re.fullmatch(r'\s*(?:per|for each|for every|divided by|over)\s+', between):
            start = self.spans[0][2]
            self.take(start, self.spans[1][1])
            made = Metric(id=f'ratio:{a.id}/{b.id}', name=f'{a.name} per {b.name.lower().removesuffix("s")}', kind='ratio', of=a.id, by=b.id, unit=a.unit if a.unit == 'currency' else 'number', description=f'{a.name} divided by {b.name.lower()}.')
            self.local[made.id] = made
            self.metrics = [made.id]

    def gross_and_net(self):
        """ "gross and net revenue": the last word belongs to both names."""
        m = re.search(r'\b(\w+) (?:and|vs|versus|to) (\w+) (\w+)\b', self.text)
        if m:
            names = {key(p): x.id for x in self.known.metrics.values() for p in (x.name, *x.also_called)}
            one, two = names.get(key(f'{m[1]} {m[3]}')), names.get(key(f'{m[2]} {m[3]}'))
            if one and two and one != two:
                self.spans = [(one, m.start(1), m.end(1)), (two, m.start(2), m.end(3))]
                self.metrics = [one, two]

    def comparisons(self):
        text = self.text
        # "What about the month before?" moves the answer back; "compared with the month before" adds to it.
        if self.previous and self.previous.window and (m := re.fullmatch(r'\W*(?:(?:ok|okay|so|and|then|now)\W+)*(?:(?:what|how) about\W+|and\W+|show(?: me)?\W+)?(?:the )?(?:one )?(?:(day|week|month|quarter|year|period) (?:before|earlier|prior)(?: (?:that|it))?|period before(?: that)?)\W*', self.whole_text)):
            self.moved = (m[1] if m[1] != 'period' else None, 1)
            self.text, self.compares = ' ' * len(text), False
            return
        if m := self.grab(r'\b(?:year[ -]over[ -]year|year[ -]on[ -]year|yoy)\b|\b(?:the )?same (?:day|week|month|quarter|period|time)(?: of)?(?: the)? (?:last|previous|prior) year\b|\b(?:a|one) year (?:earlier|ago|before)\b|\bthe year before\b|\blast year\'s\b'):
            self.compare_as = 'year'
        elif m := self.grab(r'\b(?:(day|week|month|quarter)[ -](?:over|on)[ -]\1|(d|w|m|q)o\2)\b'):
            self.compare_as = 'previous'
            self.compare_unit = m[1] or {'d': 'day', 'w': 'week', 'm': 'month', 'q': 'quarter'}[m[2]]
        elif m := self.grab(r'\b(?:the )?(?:(day|week|month|quarter|year|period)s? (?:before|earlier|prior)(?: that)?|(?:previous|prior|preceding|last) period|period before)\b'):
            self.compare_as = 'previous'
        if m := self.grab(r"\bthan (?:their|its|the)(?: own)? (?:usual )?(?:(daily|weekly|monthly|quarterly|yearly) )?average (?:over|in|for|of|across|during) (?:the )?(?:previous|last|prior|past|preceding) (\d+|\w+) (day|week|month|quarter|year)s?\b"):
            count = NUMBERS.get(m[2]) if m[2] in NUMBERS else int(m[2]) if m[2].isdigit() else None
            if not count or m[1] and GRAINS[m[1]] != m[3]:
                raise Unread('Say the average as one period and a number of the same periods, such as "their monthly average over the previous 12 months".')
            self.average = (count, m[3])
            found = self.grab(r'\b(lower|less|fewer|smaller|higher|more|greater|larger)\b')
            if not found:
                raise Unread('Say whether you want the groups above or below their average.')
            self.threshold = Threshold(on='change', operator='lt' if found[1] in ('lower', 'less', 'fewer', 'smaller') else 'gt', value=0)
        if self.beside:
            text = self.text
        self.compares = bool(self.compare_as or self.average or re.search(rf'\b(?:compared?|comparison|versus|vs|against|relative to|than|differ\w*|changed?|contributed?|{UP}|{DOWN})\b|\bup or down\b|\bgo(?:ne)? (?:up|down)\b|\bwent (?:up|down)\b|{HIGHER}', text))

    def numbers(self):
        """ "more than 10,000", "at least 3", "5 or more" with where they stand."""
        pattern = rf'\b(?:({OVER})|({UNDER}))\s+(?:a\s+|an\s+)?[$€£]?(\d[\d,]*(?:\.\d+)?|{"|".join(NUMBERS)})\s*(k|m|thousand|million)?\b(?!\s*(?:day|week|month|quarter|year)s?\b)(%?)|[$€£]?\b(\d[\d,]*)\s*(?:\+|or more\b)'
        for m in list(re.finditer(rf'\b(?:exactly|only|just)\s+(\d[\d,]*|{"|".join(NUMBERS)})\b(?!\s*(?:day|week|month|quarter|year)s?\b)|\b(once)\b(?!\s+(?:a|per|we|they))', self.text)):
            if m[2] and re.search(r'\bthan\s+$', self.text[:m.start()]):
                continue
            if not m[2]:
                self.limits.append(('eq', NUMBERS[m[1]] if m[1] in NUMBERS else amount(m[1], None), m.start(), m.end()))
                self.take(*m.span())
        for m in list(re.finditer(pattern, self.text)):
            word, text = m[1] or m[2] or 'at least', m[3] or m[6]
            if word == 'over' and re.fullmatch(r'20[0-4]\d', text):
                continue
            value = NUMBERS[text] if text in NUMBERS else amount(text, m[4])
            operator = 'gte' if word in ('at least', 'no less than', 'no fewer than', 'minimum of') else 'lte' if word in ('at most', 'no more than', 'up to', 'maximum of') else 'gt' if m[1] else 'lt'
            self.limits.append((operator, value, m.start(), m.end()))
            self.take(*m.span())

    def find_periods(self):
        self.grab(r'\b(?:of )?all[ -]time\b|\bso far\b|\bto date\b(?!\w)|\bsince the (?:start|beginning)\b') if not re.search(r'\b(?:year|quarter|month) to date\b', self.text) else None
        context = None
        if self.previous and self.previous.window and self.previous.window.start:
            context = int(self.previous.window.start[:4])
        try:
            self.windows = periods.find(self.text, self.today, context if self.follows_by_words() else None)
        except PeriodError as exc:
            raise Unread(str(exc)) from exc
        for w in self.windows:
            # "By month from January 2026" runs from there; "revenue from January 2026" is that month.
            if w.bare is None and w.window.end and not w.ends and re.search(r'\bfrom\s+$', self.whole_text[:w.start]) and (self.previous and self.previous.grain or re.search(r'\b(?:by|per|each|every) (?:day|week|month|quarter)\b|\b(?:daily|weekly|monthly|quarterly|trend)\b', self.whole_text)):
                w.window = periods.find(f'since {self.whole_text[w.start:w.end]}', self.today)[0].window
            self.take(w.start, w.end)
            for m in re.finditer(r'\b(?:in|during|over|for|on|within|of)(?:\s+the)?\s+$', self.text[:w.start]):
                self.take(m.start(), w.start)

    def follows_by_words(self):
        return bool(self.previous) and not self.reset and bool(re.search(FOLLOWS, self.whole_text) or not self.metrics)

    def find_filters(self):
        for quoted in list(re.finditer(r'"([^"]+)"|(?<!\w)\'([^\']+)\'(?!\w)', self.text)):
            self.take(quoted.start(), quoted.start() + 1)
            self.take(quoted.end() - 1, quoted.end())
        found = []
        segments = [(p, s) for s in self.known.segments for p in (s.name, *s.also_called)]
        for segment, start, end in self.phrases(segments):
            dimension = next(d for d in self.known.dimensions if d.name == segment.dimension)
            found.append((start, end, {(dimension.name, tuple(dimension.columns)): segment.values}))
            self.readings.append((segment.name, f"{dimension.name.lower()} is {' or '.join(segment.values)}"))
        for start, end, *_ in found:
            self.take(start, end)
        found += [(s, e, {o: [v] for o, v in owners.items()}) for s, e, owners in self.values()]
        found.sort(key=lambda f: f[0])
        last = None
        for start, end, owners in found:
            before = self.text[:start]
            linked = last and re.fullmatch(rf'[\s,]*(?:(?:and|or|nor|&)\s+|n?or\s+(?:in|from|with|by|at|on)\s+)?(?:the\s+)?', self.text[last[1]:start]) is not None
            negated = bool(re.search(NOT + r'[\s-]+(?:in |from |to |for |with |by |at |on |any |the |a |an |of |all |customers? |orders? |in the )*$', before))
            if linked and not negated:
                negated = last[2]
            item = {'start': start, 'end': end, 'owners': owners, 'negated': negated, 'linked': linked}
            self.filters.append(item)
            last = (start, end, negated)
        self.kinds_of_row(segments)
        for item in self.filters:
            self.take(item['start'], item['end'])
        self.text = re.sub(NOT + rf'(?=[\s-]+(?:in |from |to |for |with |by |at |on |any |the |a |an |of |all |customers? |orders? )*{GONE})', lambda m: GONE * len(m[0]), self.text) if any(f['negated'] for f in self.filters) else self.text
        self.text = re.sub(r'\bbut\b', lambda m: GONE * len(m[0]), self.text) if self.filters else self.text

    def kinds_of_row(self, segments):
        """ "How many support tickets": rows of a table of events, named by their type."""
        if self.metrics or self.subject or not (m := re.search(r'\b(?:how many|number of|count of)\s+(?:(?:different|the|all|our|total)\s+)*$|^\W*count\s+$', self.text[:min((f['start'] for f in self.filters), default=0)])):
            return
        first = min(self.filters, key=lambda f: f['start'])
        kinds = [(o, c) for o in first['owners'] for c in o[1] if {'type', 'kind', 'event', 'action'} & set(words(c.split('.')[1]))]
        if len(kinds) == 1 == len(first['owners']) and not first['negated'] and not re.match(r'\s+(?:[a-z]+s)\b(?<!was)(?<!s was)', self.text[first['end']:]):
            self.subject = kinds[0][1].split('.')[0]
            self.take(m.start(), m.end())

    def common_words(self):
        """ "Most common", "best selling": the ranking word is kept, what follows it says nothing more."""
        if m := re.search(r'\b(?:most|least)\s+(?:common|frequent|often|popular)\b', self.text):
            self.frequent = bool(re.search(r'common|frequent|often', m[0]))
            self.text = self.text[:m.start()] + re.sub(r'(?<=most|east)\s+\w+', lambda w: ' ' * len(w[0]), m[0]) + self.text[m.end():]
        self.text = re.sub(r'(?<=\bbest)[- ]selling\b|(?<=\btop)[- ]selling\b', lambda m: ' ' * len(m[0]), self.text)

    def find_splits(self):
        names = self.dimension_names()
        counted = re.search(r'\bhow many\s+(?:(?:different|distinct|unique|of our|of the|our)\s+)?|\b(?:number|count) of\s+(?:(?:different|distinct|unique)\s+)?|^\W*count\s+(?:the\s+|all\s+)?|(?:\b(?:percentage|percent|share|proportion|fraction)|(?<!\d)%) of\s+(?:our\s+|all\s+|the\s+)?', self.text)
        mentions = self.phrases([(p, i) for i, (p, _) in enumerate(names)])
        self.entities = []
        for index, start, end in mentions:
            split = names[index][1]
            before, after = self.text[:start], self.text[end:]
            word = self.text[start:end]
            plural = singular(word.split()[-1]) != word.split()[-1]
            table = self.owner_of(split)
            led = re.search(r'\b(?:by|per|each|every|which|across)\s+(?:the |our )?$', before)
            beside = None if led else next((f for f in self.filters if re.fullmatch(rf'[\s{GONE}]*(?:=|is|the|in|of|:)?[\s{GONE}]*', self.text[f['end']:start] if f['end'] <= start else self.text[end:f['start']]) and split.name in {o for o, _ in f['owners']}), None)
            if m := re.search(r'\b(?:remove|drop|clear|without|no more|lift|ignore|undo) (?:the |that |any )?$', before) if re.match(r'\s+(?:filter|restriction|condition|limit)s?\b', after) else re.search(r'\b(?:all|every|any|across all) $', before) if self.previous and not self.metrics and plural else None:
                self.dropped.append(split)
                self.take(m.start(), end + (re.match(r'\s+(?:filter|restriction|condition|limit)s?\b', after) or re.match('', after)).end())
                continue
            if beside:
                self.take(start, end)
                for f in self.filters:  # "the West region" settles which column was meant.
                    if f is beside:
                        f['owners'] = {o: v for o, v in f['owners'].items() if o[0] == split.name}
                continue
            if m := re.search(r'(?:\b(?:have|has|had|with) no|\bno|\bwithout (?:an?|any)?|\bmissing(?: an?| the)?|\bunknown|\bempty|\bblank)\s+$', before):
                if not table:
                    tail = re.match(r'\s+(?:recorded|set|listed|given|stored|filled in)\b', after)
                    self.filters.append({'start': start, 'end': end, 'owners': {(split.name, tuple(split.columns)): [None]}, 'negated': False, 'linked': False})
                    self.take(m.start(), end + (tail.end() if tail else 0))
                    continue
            between = counted and start >= counted.end() and self.text[counted.end():start]
            # "How many enterprise customers had more than ...": a condition stands between the two.
            described = between and self.limits and GONE in between and not between.strip(f' {GONE}') and any(counted.end() <= f['start'] and f['end'] <= start for f in self.filters if 'start' in f)
            if table and counted and (counted.end() == start or described):
                self.subject = table
                self.entities.append((table, start, end))
                if re.match('per|share|prop|frac|%', counted[0].strip()):
                    self.show, self.share_at = 'share', end
                self.take(counted.start(), end)
                continue
            trigger = re.search(rf'(?:\b(?:by|per|each|every|across|which|what|which of our|which of the|between|among|down by|split by|of our|of the)|\b(?:{HIGH}|{LOW})|\b(?:top|bottom)\s+(?:\d+|\w+)|\d)\s+(?:the |our |different |individual )?$', before)
            joined = self.splits and re.search(rf'{GONE}\s*(?:,|and|&|, and)\s+(?:by |per )?$', before) and self.splits[-1][2] <= start
            if table and trigger and re.search(rf'\b(?:{HIGH}|{LOW})\s+$', before) and (self.splits or re.search(r'\b(?:which|what) (?:day|week|month|quarter|year)\b', before)):
                self.entities.append((table, start, end))  # "Which product has the most orders" ranks products.
                continue
            if table and plural and (done := re.search(r'\b(?:placed|made|bought|ordered|submitted|created|raised|opened|booked|generated)\s+by\s+(?:the |our )?$', before)):
                self.take(*done.span())
                self.entities.append((table, start, end))  # "Orders placed by customers who ..." says whose, not one row each.
                continue
            if trigger or joined or plural and not table:
                asked = re.search(r'\b(?:in|within|for|per|of)?\s*(?:each|every)\s+$', before)
                self.splits.append((split, start, end, plural, bool(asked)))
                self.take(start, end)
                self.taken.append((start, end, before[-12:]))
            elif table:
                self.entities.append((table, start, end))
        for name, table in self.table_names():  # Tables that are not a split still name what is counted.
            for _, start, end in self.phrases([(name, table)]):
                if not any(s <= start < e for _, s, e in self.entities):
                    if self.subject is None and (m := re.search(r'(?:\bhow many|\b(?:number|count) of|^\W*count)\s+(?:(?:different|distinct|unique|the|all|our)\s+)*$', self.text[:start])):
                        self.subject = table
                        self.take(m.start(), start)
                    self.entities.append((table, start, end))
        self.entities.sort(key=lambda e: e[1])
        if self.subject is None and (m := re.search(rf'\b(?:how many|(?:number|count) of)\s+(?:(?:different|distinct|unique|the|all|our|{GONE}+)\s+)*$', self.text[:self.entities[0][1]] if self.entities else '')):
            self.subject = self.entities[0][0]
            self.take(m.start(), m.end())
        # "Top 5 products ... in each category": the best few inside every group.
        inside = [s for s in self.splits if s[4]]
        if len(self.splits) == 2 and len(inside) == 1 and re.search(rf'\b(?:top|bottom)\b|\b(?:{HIGH}|{LOW})\b', self.text):
            self.within = inside[0][0].name
            self.splits.sort(key=lambda s: not s[4])

    def find_grain(self):
        if self.grab(r'\b(?:which |what |by |per )?(?:day|days) of (?:the )?week\b|\bby weekday\b|\bwhich weekday\b'):
            self.grain = 'weekday'
        elif m := self.grab(r'\b(daily|weekly|monthly|quarterly|yearly|annual|annually)\b'):
            self.grain = GRAINS[m[1]]
        elif m := re.search(rf'\b(?:{HIGH}|{LOW})[\s{GONE}]+(day|week|month|quarter|year)\b', self.text):
            self.grain = m[1]
            self.take(*m.span(1))
        elif m := self.grab(r'\b(?:by|per|each|every|which|what|a|for each|and)\s+(?:calendar )?(day|week|month|quarter|year)s?\b(?:\s+(?:by|over|after)\s+\1\b)?|\b(day|week|month|quarter|year) by \2\b'):
            self.grain = m[1] or m[2]
        elif self.grab(r'\bover time\b|\btrend(?:s|ing)?\b(?! of the)'):
            self.grain = 'month'
            self.readings.append(('over time', 'by month'))
        if self.grain and re.search(r'\baverage\b|\bmean\b|\bavg\b', self.text):
            self.grab(r'\b(?:on )?average\b|\bmean\b|\bavg\b')
            self.show = 'mean'

    def find_operations(self):
        if self.grab(r'\bcumulative(?:ly)?\b|\brunning (?:total|sum)(?: of| for)?\b|\baccumulated\b'):
            self.show = 'running'
        elif m := re.search(rf'(?:\bwhat\s+)?(?:\b(?:share|percentage|percent|proportion|fraction)\b|(?<![\d ])%|(?<!\d) %)(?: of(?: the| our)?(?: total)?)?|\bas a (?:share|percentage|percent)(?: of (?:the )?(?:total|whole|all))?\b', self.text):
            self.take(*m.span())
            self.show = 'share'
            self.share_at = m.end()

    def find_rank(self):
        text = self.text
        number = None
        if m := re.search(rf'\b(top|bottom|first|best|worst)\s+(\d+|{"|".join(NUMBERS)})\b|\b(\d+|{"|".join(NUMBERS)})\s+(?={HIGH}|{LOW})', text):
            number = m[2] or m[3]
            number = NUMBERS[number] if number in NUMBERS else int(number)
            if not 1 <= number <= 1000:
                raise Unread(f'"{m[0]}" does not leave anything to show. Use a number between 1 and 1000.')
        high, low = re.search(rf'\b(?:{HIGH})\b', text), re.search(rf'\b(?:{LOW})\b', text)
        if self.longest is not None and not (high or low):
            self.rank, self.rank_word, self.falls = Rank(descending=self.longest, limit=number), 'top', False
            return
        fast = re.search(rf'\b({FAST})\b', text)
        up, down = re.search(rf'\b(?:{UP})\b', text), re.search(rf'\b(?:{DOWN})\b', text)
        if high and low:
            raise Unread('Ask for the highest or the lowest, one at a time.')
        if self.average and not (high or low or fast):
            return
        if high or low or fast:
            word = (high or low or fast)[0]
            descending = bool(high) or bool(fast) and word != 'slowest'
            by = 'value'
            if up or down:
                by = 'percent' if fast or re.search(r'\bpercent(?:age)?\b|%', self.whole_text) else 'change'
                descending = descending if up else not descending
            elif fast:
                raise Unread(f'Say what "{word}" should measure, such as growth between two periods.')
            elif word in ('best', 'worst'):
                chosen = self.metrics or (self.previous.metrics if self.previous else [])
                descending = self.good_is_high(chosen[0], word) if chosen else descending
                descending = descending if word == 'best' else not descending
            for item in (high, low, fast):
                if item:
                    self.take(*item.span())
            if number is not None:
                self.grab(rf'(?:(?<={GONE})\s*|\b)(?:\d+|{"|".join(NUMBERS)})\b')
            self.rank = Rank(by=by, descending=descending, limit=number)
            self.rank_word = word
        elif number is not None:
            self.grab(rf'\bfirst\s+(?:\d+|{"|".join(NUMBERS)})\b')
            self.rank = Rank(limit=number)
            self.rank_word = 'top'
        self.falls = bool(down)
        if up or down or self.compares:
            for pattern in (*[r'\b(?:up|down)\b'] * bool(re.search(HIGHER, self.whole_text)), rf'\b(?:{UP}|{DOWN})\b', r'\bcontribut(?:e|ed|es|ing|ion)\b', r'\b(?:up or down|(?:go|gone|went) (?:up|down))\b', r'\bdiffer\w*\b'):
                while self.grab(pattern):
                    pass

    def good_is_high(self, name, word):
        metric = self.known[name]
        if metric.lower_is_better is not None:
            return not metric.lower_is_better
        if {'cost', 'refund', 'refunded', 'churn', 'spend', 'cancelled', 'return'} & set(key(metric.name)) and not {'on'} & set(key(metric.name)):
            raise Unread(f'For {metric.name.lower()}, "{word}" could mean the highest or the lowest. Say which.')
        return True

    # ---------------------------------------------------------------- questions about rows, without a defined metric

    def make(self, metric):
        same = self.known.same_as(metric)
        if same.id != metric.id:
            return same.id
        self.local[metric.id] = metric
        return metric.id

    def date_of(self, table):
        from app.query_engine.compositional import CoverageError, date_field
        try:
            return date_field(self.catalog, table).column
        except CoverageError:
            return None

    def count_of(self, table):
        noun = phrase(table)
        return self.make(Metric(id=f'count:{table}', name=noun.capitalize(), kind='count', table=table, date=self.date_of(table), description=f'Every row of {noun}.'))

    def number_columns(self, table):
        from app.query_engine.compositional import numeric_fields
        return [c.name for c in numeric_fields(self.catalog, table)]

    def plain_measure(self):
        """A measure made of the database's own names: a count of rows, or one number column."""
        if self.subject:
            self.metrics = [self.count_of(self.subject)]
            return
        if self.frequent and self.rank and len(self.splits) == 1 and len(self.splits[0][0].columns) == 1 and self.owner_of(self.splits[0][0]) is None:
            table = self.splits[0][0].columns[0].split('.')[0]  # "The most common refund reason" is on the most refunds.
            self.metrics, self.sure = [self.count_of(table)], True
            return
        columns = [(phrase(c), (t, c)) for t in self.catalog.tables for c in self.number_columns(t)]
        for t in self.catalog.tables:  # "Payment amount" for the one amount in payments.
            money = [c for c in self.number_columns(t) if {'amount', 'total', 'value', 'price'} & set(words(c))]
            if len(money) == 1:
                columns += [(f'{singular(words(t)[-1])} {w}', (t, money[0])) for w in ('value', 'amount', 'total', 'size') if key(f'{words(t)[-1]} {w}') not in {key(p) for p, _ in columns}]
        found = self.phrases(columns)
        kinds = {'average': r'\b(?:average|avg|mean|typical)\b', 'median': r'\bmedian\b', 'max': r'\b(?:largest|biggest|highest|maximum|max|greatest)\b(?:\s+single)?', 'min': r'\b(?:smallest|lowest|minimum|min)\b(?:\s+single)?', 'sum': r'\b(?:total|sum of|sum|overall)\b'}
        kind = next((k for k, p in kinds.items() if re.search(p, self.text if self.splits else self.whole_text)), None)
        if not found and (m := re.search(r'\b(?:do|did|have|are) we (?:spend|spent|spending)\b', self.text)):
            spend = list({o for _, o in columns if {'spend', 'spent', 'cost'} & set(key(o[1]))})
            if len(spend) == 1:
                found, kind = [(spend[0], m.start(), m.end())], 'sum'
        if not found and kind in ('max', 'min') and not self.splits:
            for table, start, end in self.entities:
                if len(own := self.number_columns(table)) == 1:
                    found = [((table, own[0]), start, end)]
                    self.grab(r'\bsingle\b')
                    self.rank = None
        limit = next((l for l in self.limits), None)
        if len(found) == 1 and not (limit and self.entities):
            (table, column), start, end = found[0]
            if len({o for _, o in columns if o[1] == column}) > 1 and not any(t == table for t, _, _ in self.entities):
                return
            if kind is None and not {'amount', 'total', 'revenue', 'quantity', 'price', 'spend', 'cost', 'click', 'sale'} & set(key(column)):
                return
            if kind in ('max', 'min') and (self.splits or self.grain):
                kind = 'sum'
            else:
                self.grab(kinds[kind]) if kind else None
            kind = kind or 'sum'
            self.take(start, end)
            noun = phrase(column)
            title = {'sum': 'Total' if noun == 'total' else f'Total {noun}', 'average': f'Average {noun}', 'median': f'Median {noun}', 'max': f'Highest {noun}', 'min': f'Lowest {noun}'}[kind]
            self.metrics = [self.make(Metric(id=f'{kind}:{table}.{column}', name=title, kind=kind, table=table, column=column, date=self.date_of(table), description=f'{title} over the rows of {phrase(table)}.', unit='currency' if {'amount', 'total', 'price', 'revenue', 'spend', 'cost'} & set(key(column)) else 'number'))]
            return
        if self.previous and not self.reset:
            facts = [e for e in self.entities if singular(self.whole_text[e[1]:e[2]].split()[-1]) != self.whole_text[e[1]:e[2]].split()[-1]]
            if len(facts) == 1 and not (self.splits or self.limits) and re.search(r'\b(?:instead|show|what about|how about|switch to|now|use)\b', self.whole_text) and not re.search(NOT, self.whole_text):
                self.metrics = [self.count_of(facts[0][0])]
                if not self.catalog.tables[facts[0][0]].foreign_keys and self.previous.window:
                    raise Unread(f'Say how to count {phrase(facts[0][0])}: a period can date when they were added, or when they did something.', 'unclear', [m.name for m in self.known.metrics.values() if m.kind == 'count_distinct' and route(self.catalog, m.table, facts[0][0])][:4])
            return
        if (m := re.search(r'\bwhen (?:was|is|did)\b|\bdates? of\b|\bon what date (?:was|is|did)\b', self.text)) and (n := re.search(r'\b(first|earliest|oldest|last|latest|newest|most recent)\b', self.text)) and len(self.entities) == 1:
            table = self.entities[0][0]
            if column := self.date_of(table):
                self.take(*m.span())
                self.take(*n.span())
                early = n[1] in ('first', 'earliest', 'oldest')
                self.metrics = [self.make(Metric(id=f"{'min' if early else 'max'}:{table}.{column}", name=f"{'First' if early else 'Last'} {phrase(column)}", kind='min' if early else 'max', table=table, column=column, unit='date', description=f'{phrase(column).capitalize()} of {phrase(table)}.'))]
                self.rank = None
                return
        if (m := re.search(r'\b(?:cheapest|priciest)\b|\b(?:(?:least|most) )?expensive\b', self.text)):
            dear = bool(re.search(r'\bpriciest\b|\bmost expensive\b', self.whole_text))
            price = [(t, c) for t in self.catalog.tables for c in self.number_columns(t) if 'price' in key(c) and any(e[0] == t for e in self.entities + [(self.owner_of(s[0]), 0, 0) for s in self.splits])]
            if len(price) == 1:
                table, column = price[0]
                self.take(*m.span())
                split = next((s for _, s in self.dimension_names() if self.owner_of(s) == table), None)
                if split:
                    self.metrics = [self.make(Metric(id=f'max:{table}.{column}', name=phrase(column).capitalize(), kind='max', table=table, column=column, unit='currency', description=f'{phrase(column).capitalize()} of {phrase(table)}.'))]
                    plural = any(singular(self.whole_text[s:e]) != self.whole_text[s:e] for _, s, e in self.entities)
                    self.splits = [(split, 0, 0, plural, False)]
                    self.rank, self.rank_word = Rank(descending=dear, limit=None if plural else 1), 'top'
                    self.entities = [e for e in self.entities if e[0] == table]
                    return
        facts = [e for e in self.entities if self.catalog.tables[e[0]].foreign_keys] or self.entities
        named = list(dict.fromkeys(e[0] for e in facts))
        listed = re.search(r'\b(?:do|did) we have\b', self.whole_text) and self.splits
        if re.match(r'\W*(?:please )?(?:list|show|display|give|find|get|see|view)\b', self.whole_text) and not (self.splits or self.grain):
            return  # "List void invoices" asks for the rows, not for how many there are.
        for table, start, end in self.entities:
            noun = singular(self.whole_text[start:end].split()[-1])
            amount_of = next((x for x in self.known.metrics.values() if x.kind == 'sum' and any(key(p) == key(f'{noun} amount') for p in (x.name, *x.also_called))), None)
            if amount_of and noun != self.whole_text[start:end].split()[-1] and (m := re.search(r'\btotal\s+$', self.whole_text[:start])):
                self.sure = self.defined = True
                said = self.original[m.start():end]
                raise Unread(f'"{said}" could be how many there are or their amount. Say which.', 'unclear', [self.original.replace(said, new, 1) for new in (amount_of.name, f'Number of {self.whole_text[start:end]}')])
        # "Marketing spend" names a table but asks for an amount; "orders" can be counted.
        named = [n for n in named if any(e[0] == n and singular(self.whole_text[e[1]:e[2]].split()[-1]) != self.whole_text[e[1]:e[2]].split()[-1] for e in facts)]
        if not self.rank and named and (len(named) == 1 or listed) and (self.splits or self.grain or self.windows or self.filters):
            self.subject = named[0]
            self.metrics = [self.count_of(named[0])]
        elif self.rank and self.rank.descending and (self.splits or self.grain) and len(named) == 1 and self.rank_word in ('most', 'least', 'fewest'):
            self.subject = named[0]
            self.metrics = [self.count_of(named[0])]

    def head(self):
        """ "How many X ..." counts X, whatever is named after it.

        Later names of rows are conditions ("patients who had a visit") or what those rows belong to
        ("bills for visits in May"), so they stop being the measure.
        """
        self.asides = []
        m = re.search(r'(?:\bhow many|\b(?:number|count) of|^\W*count)\s+(?:(?:different|distinct|unique|the|all|of|our|total|new)\s+)*', self.text)
        if not m:
            return
        tables = [t for t in self.phrases(self.table_names()) if t[1] >= m.end()]
        spans = [s for s in self.spans if s[1] >= m.end()]
        nouns = sorted([(s, 0, e, o) for o, s, e in spans] + [(s, 1, e, o) for o, s, e in tables])
        if not nouns or len(re.findall(r'\w+', self.text[m.end():nouns[0][0]])) > 2 or re.search(r'\b(?:did|do|was|were|by|per|and)\b', self.text[m.end():nouns[0][0]]):
            return
        start, plain, end, owner = nouns[0]
        if not plain:
            metric = self.known[owner]
            if metric.kind != 'count' or metric.only:
                return
            table = metric.table
        else:
            table = owner
        gone = []
        for name, s, e in spans:
            other = self.known[name]
            if s < end or other.kind != 'count' or other.table == table or re.search(r'(?:\b(?:and|or|plus|by|per|each|every|vs|versus|than \d+|with|how many|number of)|[,&/])\s+(?:the |our |how many |number of |total )*$', self.text[:s]) and not re.search(r'\bwith\s+$', self.text[:s]):
                continue
            if route(self.catalog, other.table, table) or route(self.catalog, table, other.table):
                self.asides.append((other.table, s, e, name if other.only else None))
                gone.append((name, s, e))
        if gone:
            self.spans = [s for s in self.spans if tuple(s) not in gone]
            self.metrics = list(dict.fromkeys(m for m, _, _ in self.spans))
            if not self.metrics:
                self.subject = table
        if not plain:
            self.subject = table

    def side_by_side(self):
        """Two measures are shown together only when the question joins them. "Revenue from new customers" does not."""
        self.beside = False
        for (_, _, end, *_), (name, start, _) in zip([(n, s, e) for n, s, e in self.spans], self.spans[1:]):
            between = self.text[end:start]
            if self.spans[0][0] == name or re.fullmatch(r'\s*(?:,|&|\+|and|or|plus|as well as|per|for each|for every|divided by|over|vs\.?|versus|against|compared (?:to|with)|to|,? and)?\s*(?:the |our |total |how many |number of |minus |less |also )*', between) or re.search(r'\b(?:difference|gap)\b', self.text):
                if re.search(r'\b(?:vs|versus|against|compared)\b', between):
                    self.beside = True
                    self.take(end, start)
                continue
            other, first = self.known[name], self.known[self.spans[0][0]]
            if re.search(r'\b(?:and|vs|versus|,)\b', between):
                continue
            if other.kind == 'count' and not other.only and first.table and other.table != first.table and route(self.catalog, first.table, other.table):
                self.asides.append((other.table, start, self.spans[1][2], None))
                self.spans = [s for s in self.spans if s[0] != name]
                self.metrics = [n for n in self.metrics if n != name]
                return
            raise Unread(f'"{self.original[self.spans[0][1]:self.spans[1][2]]}" names two measures, {first.name.lower()} and {other.name.lower()}, and I cannot tell how one limits the other. Ask for one of them, or join them with "and".', 'unclear', [first.name, other.name])

    def verb_measure(self):
        """ "How much did we refund", "how much was billed": the money metric with that word in its name."""
        m = re.search(r'\bhow much\s+(?:money |cash )?(?:(?:did|do|have|has|had) (?:we|they|customers|\w+) (\w+)|(?:was|were|is|has been|have been|got) (\w+))\b', self.text) or re.search(rf'\bdid we (\w+)()[\s{GONE}]*(?:the)?[\s{GONE}]*(?:money|cash)\b', self.text)
        if not m:
            return
        stem = lambda w: re.sub(r'(?:ings?|ions?|ed|s)$', '', w)
        wanted, plain = stem(m[1] or m[2]), {'amount', 'total', 'value', 'cash', 'money', 'gross'}
        found = [x.id for x in self.known.metrics.values() if x.unit == 'currency' and any({stem(w) for w in key(p)} - plain == {wanted} for p in (x.name, *x.also_called))]
        if len(found) == 1:
            self.take(*m.span())
            self.metrics = found
            self.readings.append((m[1] or m[2], self.known[found[0]].name))

    def of_each_row(self):
        """ "Average refund amount" beside a defined total: the average over the rows it adds up."""
        if len(self.metrics) != 1 or self.show == 'mean' or self.grain:
            return
        metric = self.component(self.metrics[0])
        if self.per_record(metric):
            return
        m = re.search(r'\b(average|avg|mean|median|largest|highest|biggest|smallest|lowest)\s+$', self.whole_text[:self.spans[0][1]]) if self.spans else None
        if not m or metric.kind != 'sum' or self.splits and m[1] in ('largest', 'highest', 'biggest', 'smallest', 'lowest'):
            return
        noun = singular(words(metric.table)[-1])
        if noun not in {w.removesuffix('ed') for p in (metric.name, *metric.also_called) for w in key(p)}:
            raise Unread(f'{metric.name} is a total. Say what the average should be over, such as per month, or use a metric that is defined as an average.')
        kind = {'average': 'average', 'avg': 'average', 'mean': 'average', 'median': 'median'}.get(m[1]) or ('min' if m[1] in ('smallest', 'lowest') else 'max')
        self.take(m.start(), m.end())
        self.rank = None
        self.metrics = [self.over_rows(metric, kind)]

    def over_rows(self, metric, kind):
        title = {'average': 'Average', 'median': 'Median', 'max': 'Highest', 'min': 'Lowest'}[kind]
        made = metric.model_copy(update={'id': f'{kind}:{metric.id}', 'kind': kind, 'name': f'{title} {metric.name.lower()}', 'also_called': [], 'detail': None, 'description': f'{title} {phrase(metric.column)} of one row of {phrase(metric.table)}. ' + metric.description})
        self.local[made.id] = made
        return made.id

    def worth_of(self):
        """ "Total value of cancelled orders" adds up an amount. A count would be a wrong answer to it."""
        m = re.search(r'\b(?:(?:total|combined|overall|average|avg|mean)\s+)?(value|worth|amount)\s+of\b', self.whole_text)
        metric = self.component(self.metrics[0]) if len(self.metrics) == 1 else None
        if not m or metric is None or metric.kind != 'count' or self.show in ('groups', 'group_share', 'mean') or re.search(r'\b(?:how many|number of|count)\b', self.whole_text):
            return
        money = [c for c in self.number_columns(metric.table) if {'amount', 'total', 'value', 'price'} & set(words(c))]
        self.sure = self.defined = True
        if len(money) != 1 or m[1] == 'amount' and not metric.only and not self.filters:
            options = [f'Total {phrase(c)}' for c in money] + [f'Number of {metric.name.lower()}']
            raise Unread(f'"{m[0].capitalize()}" {metric.name.lower()} could be an amount of money or how many there are. Say which.', 'unclear', options[:3])
        noun, kind = phrase(money[0]), 'average' if re.match(r'average|avg|mean', m[0]) else 'sum'
        title = f"{'Average' if kind == 'average' else 'Total'} {noun}" + (f' of {metric.name.lower()}' if metric.only else '')
        self.metrics = [self.make(Metric(id=f'{kind}:{metric.id}.{money[0]}', name=title, kind=kind, table=metric.table, column=money[0], date=metric.date, only=metric.only, unit='currency', description=f'{title} over the rows of {phrase(metric.table)}' + (', whatever their status.' if not metric.only and any(c.name == 'status' for c in self.catalog.tables[metric.table].columns) else '.')))]
        self.subject = None

    def exact_number(self):
        """ "an order total of 0", "visits of 30 minutes"."""
        columns = [(phrase(c), (t, c)) for t in self.catalog.tables for c in self.number_columns(t)]
        for (table, column), start, end in self.phrases(columns):
            after = re.match(r'\s*(?:(?:is|was|were|are)\s+)?(?:of|=|equals?(?: to)?|exactly|is|was)\s+(?:exactly\s+)?[$€£]?(\d[\d,]*(?:\.\d+)?)(?![\w%]|\s*(?:\+|or more))', self.text[end:])
            before = re.search(r'\b(?:had|has|have|with|of|lasted|lasting|exactly|took)\s+(?:exactly\s+)?(\d[\d,]*(?:\.\d+)?)\s+$', self.text[:start])
            if found := after or before:
                place = f'{table}.{column}'
                self.filters.append({'ready': Filter(name=phrase(column).capitalize(), columns=[place], values=[amount(found[1], None)]), 'start': start, 'end': end})
                self.take(start if after else before.start(), end + after.end() if after else end)
                return

    def attached_dates(self):
        """ "Refunds on orders placed in 2025": the period dates the orders, not the refunds."""
        parts = [self.component(p) for name in self.metrics for p in self.known_parts(name)]
        dated = {date_place(p) for p in parts}
        for w in self.windows:
            if getattr(w, 'used', False):
                continue
            near = [e for e in self.mentioned if e[2] <= w.start]
            if not near:
                continue
            table, start, end = max(near, key=lambda e: e[1])
            m = re.fullmatch(rf'[\s{GONE}]*{DATED}[\s{GONE}]*', self.whole_text[end:w.start])
            column = self.date_of(table)
            place = f'{table}.{column}'
            if not m or not column or place in dated or any(p.table == table for p in parts) or any(r.table == table for r in self.related) or not all(p.table and reach(self.catalog, p.table, [place]) for p in parts):
                continue
            if not m[1]:
                if self.catalog.tables[table].foreign_keys:
                    noun, own = phrase(table), phrase(parts[0].table)
                    said = self.original[w.start:w.end]
                    raise Unread(f'"{said}" could be the date of the {noun} or of the {own}. Say which.', 'unclear', [f"{self.original[:end]} dated {self.original[end:].strip().rstrip('?')}?"])
                continue
            window = self.settle(w, [place])
            w.used = True
            self.take(end, w.start)
            self.filters.append({'ready': Filter(name=phrase(column).capitalize(), columns=[place], operator='between', values=[window.start, window.end]), 'start': start, 'end': end})
            self.readings.append((f'{phrase(table)} {m[1]} {window.label}', f"the {phrase(column)} of those {phrase(table)}"))

    def population_dates(self):
        """ "How many patients did we see in April" is not how many were added in April."""
        if self.subject is None or not self.metrics or self.component(self.metrics[0]).table != self.subject or self.catalog.tables[self.subject].foreign_keys:
            return
        if not [w for w in self.windows if not getattr(w, 'used', False)] or not (m := re.search(ACTIVITY, self.whole_text)):
            return
        window = self.windows[-1].window.label
        options = [f"{x.name}{' in' if window[:1].isupper() or window[:1].isdigit() else ''} {window}" for x in self.known.metrics.values() if x.kind == 'count_distinct' and (path := route(self.catalog, x.table, self.subject)) and path[0][1][0][0] == x.column]
        raise Unread(f'{phrase(self.subject).capitalize()} have a date of their own, for when they were added, which is not when they did something. Say which measure you want.', 'unclear', options[:4])

    def newcomers(self):
        """ "New patients per month" are those added in that month."""
        metric = self.component(self.metrics[0])
        if metric.kind == 'count' and not metric.only and not self.catalog.tables[metric.table].foreign_keys and metric.date and (self.windows or self.grain) and self.grab(r'\bnew\b'):
            self.readings.append((f'new {phrase(metric.table)}', f'dated by {phrase(metric.date)}'))

    def against(self, filters):
        """ "How does Bupa compare with Aviva": two values of one kind, side by side."""
        if self.splits or self.grain or not self.compares or not re.search(r'\bcompar|\bvs\b|\bversus\b|\bagainst\b', self.whole_text):
            return False
        two = [f for f in filters if f.operator == 'in' and len(f.values) == 2 and not f.part]
        if len(two) != 1:
            return False
        self.splits = [(Split(name=two[0].name, columns=two[0].columns), 0, 0, True, False)]
        return True

    def spenders(self):
        """ "customers who spent more than 10,000": the defined revenue, counted per customer."""
        if not self.metrics and re.search(r'\b(?:spent|spend|spends)\b', self.text) and re.search(r'\bwe (?:spend|spent)\b', self.text) is None:
            names = {key(p): m.id for m in self.known.metrics.values() for p in (m.name, *m.also_called)}
            found = names.get(('revenue',)) or names.get(('sale',))
            costs = [m.id for m in self.known.metrics.values() if m.kind == 'sum' and m.name in {x.name for x in self.known.metrics.values() if any(key(p)[-1:] == ('spend',) for p in (x.name, *x.also_called))}]
            if len(costs) > 1:
                costs = [c for c in costs if not self.known[c].only]
            noun = re.search(r'\bspends?\b', self.text) and not re.search(r'\bspent\b|\b(?:who|that|do|does|did|customers?|people|users?)\b', self.whole_text)
            if noun and len(costs) == 1 and all(self.fits(costs[0], s[0].columns) for s in self.splits) and all(any(self.fits(costs[0], o[1]) for o in f.get('owners', ())) for f in self.filters):
                found = costs[0]  # "Paid search spend" is what we paid, not what those customers paid us.
            elif found and any(not self.fits(found, s[0].columns) for s in self.splits):  # A campaign spends; a customer spends with us.
                found = next((m.id for m in self.known.metrics.values() if 'spend' in {w for p in (m.name, *m.also_called) for w in key(p)} and all(self.fits(m.id, s[0].columns) for s in self.splits)), None)
            if found:
                self.grab(r'\b(?:who |that )?(?:have |has )?(?:spent|spend|spends)\b')
                self.metrics = [found]
                self.readings.append(('spent', self.known[found].name))

    def narrowed(self):
        """ "the median order total of completed orders": the rows of one metric, another measure."""
        m = re.search(r'\b(average|avg|mean|median|largest|highest|biggest|maximum|smallest|lowest|minimum)\b', self.whole_text)
        if len(self.metrics) != 1 or not m or self.splits:
            return
        metric = self.component(self.metrics[0])
        found = [f for f in self.phrases([(phrase(c), c) for c in self.number_columns(metric.table)]) if m.end() <= f[1]] if metric.kind == 'count' else []
        if not found and metric.kind == 'count' and m[1] not in ('average', 'avg', 'mean', 'median') and self.spans and re.fullmatch(rf'[\s{GONE}]*', self.text[m.end():self.spans[0][1]]) and singular(self.whole_text[:self.spans[0][2]].split()[-1]) == self.whole_text[:self.spans[0][2]].split()[-1]:
            money = [c for c in self.number_columns(metric.table) if {'amount', 'total', 'value'} & set(words(c))]
            found = [(money[0], m.end(), self.spans[0][2])] if len(money) == 1 else []  # "The smallest completed order".
        if len(found) == 1:
            column, start, end = found[0]
            kind = {'average': 'average', 'avg': 'average', 'mean': 'average', 'median': 'median'}.get(m[1]) or ('min' if m[1] in ('smallest', 'lowest', 'minimum') else 'max')
            self.take(m.start(), end)
            self.rank = None
            noun = phrase(column)
            made = Metric(id=f'{kind}:{metric.id}.{column}', name=f"{ {'max': 'Highest', 'min': 'Lowest'}.get(kind, kind.capitalize())} {noun} of {metric.name.lower()}", kind=kind, table=metric.table, column=column, date=metric.date, only=metric.only, unit='currency', description=f'{kind.capitalize()} {noun}, over {metric.name.lower()} only.')
            self.local[made.id] = made
            self.metrics = [made.id]

    # ---------------------------------------------------------------- conditions on related rows

    def purchases(self, entity):
        """The defined "customers who bought" metric for this kind of thing, if there is one."""
        for m in self.known.metrics.values():
            if m.kind == 'count_distinct' and {'purchasing', 'buyer', 'paying', 'bought'} & {w for p in (m.name, *m.also_called) for w in key(p)}:
                path = route(self.catalog, m.table, entity)
                if path and len(path) == 1 and path[0][1][0][0] == m.column:
                    return m
        return None

    def find_related(self):
        """ "customers who received refunds", "with more than 3 orders", "never bought"."""
        people = [e for e in self.entities if any(route(self.catalog, t, e[0]) for t in self.catalog.tables if t != e[0])]
        if self.subject and self.subject not in [p[0] for p in people]:
            people.insert(0, (self.subject, 0, 0))
        done = []
        for table, start, end in [e for e in self.entities if e[1] > 0]:
            owner = next((p for p in people if p[0] != table and p[1] <= start and p[2] <= start and route(self.catalog, table, p[0])), None)
            if owner is None or (table, start) in done:
                continue
            middle = self.text[owner[2]:start]
            if not re.fullmatch(rf"(?:who|that|which|with|without|having|have|has|had|received|receive|placed|place|made|make|got|get|gotten|bought|ordered|contains?|containing|includes?|including|never|not|no|ever|any|a|an|the|our|one|their|its|first|been|and|or|but|also|did|do|does|were|was|issued|given|in|of|[\s,{GONE}])*", middle):
                continue
            if self.subject != owner[0] and not re.search(r'\b(?:who|that|with|without|having|have|has|had|never|no|received|placed)\b', middle):
                continue
            if m := re.search(r'\b(?:their|its|a|the)?\s*first\s+$', self.text[:start]):
                path = route(self.catalog, table, owner[0])
                if self.subject == owner[0] and len(path) == 1 and (stamp := self.date_of(table)):
                    noun = phrase(table)
                    self.metrics = [self.make(Metric(id=f'first:{table}.{path[0][1][0][0]}', name=f'{phrase(owner[0]).capitalize()} by first {singular(noun)}', kind='first', table=table, column=path[0][1][0][0], date=stamp, description=f'{phrase(owner[0]).capitalize()} counted once, on the date of their first row in {noun}.'))]
                    self.take(owner[2], end)
                    done.append((table, start))
                    continue
            limit = next((l for l in self.limits if owner[2] <= l[2] and l[3] <= start and re.fullmatch(rf'[\s{GONE}]*', self.text[l[3]:start])), None)
            negated = bool(re.search(r"\b(?:never|no|not|without)\b", middle)) or bool(re.search(NOT + r'\s+(?:the\s+|any\s+|all\s+)?$', self.text[:owner[1]]) if owner[1] else False)
            if limit:
                self.limits.remove(limit)
            own = [f for f in self.filters if not f.get('used') and 'owners' in f and (owner[2] <= f['start'] and f['end'] <= start or f['start'] >= end and re.fullmatch(rf'(?:\s|{GONE}|that|which|was|were|is|are|been|or|and|,)*', self.text[end:f['start']]))]
            inner = []
            for f in own:
                fits = [o for o in f['owners'] if reach(self.catalog, table, o[1])]
                if fits and not any(reach(self.catalog, owner[0], o[1]) for o in fits):
                    f['used'] = True
                    inner.append(self.filter_of(f, fits[0]))
            window = None
            follows = [w for w in self.windows if w.start >= end and not getattr(w, 'used', False)]
            if follows and (self.subject == owner[0] or len(self.windows) > 1):
                window = self.settle(follows[0], [f'{table}.{self.date_of(table)}'])
                follows[0].used = True
            count = dict(operator=limit[0], count=int(limit[1])) if limit else {}
            noun = phrase(table)
            text = f"{phrase(owner[0])} {'without' if negated else 'with'} {'any ' if negated and not limit else ''}{noun}" + (f" ({periods_words(limit)})" if limit else '') + (f' in {window.label}' if window and window.label else '')
            meant = next((a[3] for a in self.asides if a[0] == table and a[1] <= start < a[2]), None)
            self.related.append(Related(entity=owner[0], table=table, metric=meant, negated=negated, filters=inner, window=window, label=text, **count))
            spot = re.search(NOT + r'\s+(?:the\s+|any\s+|all\s+)?$', self.text[:owner[1]]) if owner[1] else None
            self.take(spot.start() if spot else owner[1], end)
            done.append((table, start))
        self.entities = [e for e in self.entities if (e[0], e[1]) not in done]

    def sold_by(self, table):
        """A defined measure over these rows that says which of them count, such as completed orders only."""
        found = [m for m in self.known.metrics.values() if m.table == table and m.only]
        rules = {(date_place(m), str(sorted((r.table, r.column, r.keep, str(r.values)) for r in m.only))) for m in found}
        return found[0] if len(rules) == 1 else None

    def never_sold(self):
        """ "Products that were never sold": no row of theirs in a sale that counts."""
        m = re.search(r"\b(?:(?:have|has|had|were|was|did|that|which)\s+)*(?:never|not|n't)\s+(?:been\s+)?(?:sold|sell|bought|purchased|ordered)\b", self.text)
        if self.subject is None or not m or self.windows:
            return
        fits = [b] if (b := self.purchases(self.subject)) else [x for t in self.catalog.tables if route(self.catalog, t, self.subject) and (x := self.sold_by(t))]
        if len(fits) == 1:
            sold = fits[0]
            self.related.append(Related(entity=self.subject, table=sold.table, metric=sold.id, negated=True, label=f"{phrase(self.subject)} that never {'bought' if self.purchases(self.subject) else 'sold'}"))
            self.readings.append((m[0].strip(), f'no row in {sold.name.lower()}'))
            self.take(*m.span())
            self.grab(r'\b(?:anything|something)\b')
            if self.metrics:
                self.subject = None

    def bought(self):
        if self.subject is None:
            return
        m = re.search(BOUGHT, self.text)
        far = [f for f in self.filters if not f.get('used') and 'owners' in f and not any(reach(self.catalog, self.subject, o[1]) for o in f['owners'])]
        kinds = bool(far) and all({'type', 'kind', 'event', 'action'} & set(words(o[1][0].split('.')[1])) for f in far for o in f['owners'])
        did = bool(far) and all((f['start'], f['end']) in self.deeds for f in far)
        held = None if m or did or not far else re.search(HOLDING if not kinds else rf'{HOLDING}|{PLACED}|\bcontacted\b', self.text[:far[0]['start']])
        if not (m or did or held):
            return
        buyers = self.purchases(self.subject)
        if far:
            places = [next(iter(f['owners'])) for f in far]
            fits = [t for t in self.catalog.tables if route(self.catalog, t, self.subject) and all(reach(self.catalog, t, p[1]) for p in places)]
            if len(fits) != 1:
                return
            window, counts = None, self.sold_by(fits[0]) if m else None
            if self.windows and (counts and date_place(counts) or did or kinds):
                window = self.settle(self.windows[-1], [date_place(counts) if counts else f'{fits[0]}.{self.date_of(fits[0])}'])
                if len(self.windows) > 1:
                    raise Unread('Use one period here.')
                self.windows[0].used = True
            elif self.windows:
                stamp = next((f'{t}.{d}' for t in [fits[0], *[p for _, p in self.parents(fits[0])]] if (d := self.date_of(t))), None)
                if stamp and not (held and self.date_of(self.subject)):
                    raise Unread(f'Say this without a period, or ask for {phrase(self.subject)} by {phrase(stamp.split(".")[0])} instead.')
            for f in far:
                f['used'] = True
            # "Both Software and Hardware": no one row is both, so each needs a row of its own.
            alone = len({p[1] for p in places}) < len(places)
            for group in ([[pair] for pair in zip(far, places)] if alone else [list(zip(far, places))]):
                named = ', '.join(str(v) for f, _ in group for v in next(iter(f['owners'].values())))
                self.related.append(Related(entity=self.subject, table=fits[0], metric=counts.id if counts else None, filters=[self.filter_of(f, p) for f, p in group], window=window, label=f"{phrase(self.subject)} linked to {phrase(fits[0])} with {named}" + (f' in {window.label}' if window and window.label else '')))
            if alone:
                self.grab(r'\bboth\b')
            if m or held:
                self.readings.append(((m or held)[0], f'counted as in {counts.name.lower()}' if counts else f'rows of {phrase(fits[0])}' if kinds else f'any row of {phrase(fits[0])}, whatever the order status'))
                self.take(*(m or held).span())
            for table, start, end in self.entities:
                if route(self.catalog, fits[0], table) is not None:
                    self.take(start, end)
            self.entities = [e for e in self.entities if route(self.catalog, fits[0], e[0]) is None]
        elif buyers:
            self.take(*m.span())
            self.readings.append((m[0].split()[0], buyers.name))
            both = len(self.windows) == 2
            if both:
                gap = self.text[self.windows[0].end:self.windows[1].start]
                negated = re.search(r'\b(?:but |and )?not\b|\bbut never\b|\bwithout\b', gap)
                if not negated and not re.search(r'\band\b', gap):
                    raise Unread('Say whether you mean customers in both periods, or in one and not the other.')
                year = next((int(w.window.start[:4]) for w in self.windows if not w.bare), None)
                if year and any(w.bare for w in self.windows):
                    for i, w in enumerate(self.windows):
                        if w.bare:
                            self.windows[i] = periods.find(self.whole_text[w.start:w.end], self.today, year)[0]
                            self.windows[i].start, self.windows[i].end = w.start, w.end
                for i, w in enumerate(self.windows):
                    window = self.settle(w, [date_place(buyers)])
                    self.related.append(Related(entity=self.subject, table=buyers.table, metric=buyers.id, negated=bool(i and negated), window=window, label=f"{'did not buy' if i and negated else 'bought'} in {window.label}"))
                self.take(self.windows[0].end, self.windows[1].start)
                self.windows = []
                self.grab(r'\bboth\b')
            else:
                self.metrics = [buyers.id]
                self.subject = None

    def parents(self, table):
        from app.query_engine.contracts import links
        return links(self.catalog, table)

    def signups(self):
        """ "customers who signed up in 2026": a date of the customer, not of their orders."""
        m = re.search(SIGNED, self.text)
        if not m:
            return
        marks = {'signup', 'sign', 'signed', 'joined', 'join', 'registered', 'registration', 'created', 'enrolled'}
        places = [f'{t.name}.{c.name}' for t in self.catalog.tables.values() for c in t.columns if is_date_name(c.name) and marks & set(words(c.name))]
        named = [p for p in places if any(p.split('.')[0] == e[0] for e in [*self.entities, (self.subject,)])]
        places = named or places
        if len(places) != 1:
            return
        place = places[0]
        after = [w for w in self.windows if w.start >= m.end() and not getattr(w, 'used', False)]
        self.take(*m.span())
        table = place.split('.')[0]
        for name, start, end in self.entities:
            if name == table:
                self.take(start, end)
        self.entities = [e for e in self.entities if e[0] != table]
        dated = {date_place(self.component(p)) for name in self.metrics for p in self.known_parts(name)} | {self.component(p).start for name in self.metrics for p in self.known_parts(name)}
        if place in dated and self.show != 'share' or not after:
            if not after and place not in dated:
                raise Unread('Say when those customers signed up.')
            return
        window = self.settle(after[0], [place])
        after[0].used = True
        self.filters.append({'ready': Filter(name=phrase(place.split('.')[1]).capitalize(), columns=[place], operator='between', values=[window.start, window.end]), 'start': m.start(), 'end': m.end()})
        self.readings.append((f'signed up in {window.label}', f"{place.replace('.', ' ')} in that period"))

    def component(self, name):
        return self.local.get(name) or self.known[name]

    def known_parts(self, name):
        return Definitions(self.known.metrics.values(), local=[*self.known.local.values(), *self.local.values()]).parts(name)

    # ---------------------------------------------------------------- putting it together

    def filter_of(self, item, owner):
        return Filter(name=owner[0], columns=list(owner[1]), operator='not_in' if item['negated'] else 'in', values=item['owners'][owner])

    def settle(self, found, places):
        """Give a month without a year its year, from the data. Two possible years are a question."""
        if found.bare is None:
            return found.window
        years = sorted({y for p in places if p and not p.endswith('.None') for y in self.years(p, found.bare)})
        said = self.whole_text[found.start:found.end]
        name = {'month': lambda b: date(2000, b[1], 1).strftime('%B'), 'quarter': lambda b: f'Q{b[1]}', 'half': lambda b: f"the {'first' if b[1] == 1 else 'second'} half", 'day': lambda b: date(2000, b[1], b[2]).strftime('%B %-d')}[found.bare[0]](found.bare)
        if not years:
            raise Unread(f'There is nothing dated in {name}. Say which year you mean.')
        if len(years) > 1:
            question = self.original.rstrip('?.! ')
            at = found.end
            raise Unread(f"This data has {name} in {', '.join(map(str, years[:-1]))} and {years[-1]}. Which year do you mean?", 'unclear', [f'{question[:at]} {y}{question[at:]}' for y in reversed(years)])
        self.readings.append((said, f'{name} {years[0]}, the only one in this data'))
        return periods.find(said, self.today, years[0])[0].window

    def choose_filters(self, metrics):
        """Pick the column each value belongs to: one that every measure can be filtered by."""
        parts = [self.component(p) for name in metrics for p in self.known_parts(name)]

        def usable(columns):
            try:
                return all(self.reaches(p, columns) for p in parts)
            except DefinitionError:
                return False
        chosen = []
        for item in self.filters:
            if item.get('used'):
                continue
            if 'ready' in item:
                chosen.append((item, item['ready']))
                continue
            owners = [o for o in item['owners'] if usable(o[1])] or list(item['owners'])
            if len(owners) > 1:
                close = [o for o in owners if any(p.table == c.split('.')[0] for p in parts for c in o[1])]
                owners = close if len(close) == 1 else owners
            if len(owners) > 1:
                value = item['owners'][owners[0]][0]
                raise Unread(f'"{value}" is a value of {" and ".join(o[0].lower() for o in owners)}. Say which you mean.')
            chosen.append((item, self.filter_of(item, owners[0])))
        merged = []
        for item, f in chosen:
            f = f.model_copy(update={'part': self.show == 'share' and item['start'] >= getattr(self, 'share_from', 0) and 'start' in item})
            same = next((m for m in merged if m.name == f.name and m.operator == f.operator and f.operator in ('in', 'not_in')), None)
            if same is None and any(m.name == f.name and m.operator == 'in' == f.operator for m in merged):
                same = next(m for m in merged if m.name == f.name)
            if same:
                same.values += [v for v in f.values if v not in same.values]
            else:
                merged.append(f)
        for f in merged:
            for part in parts:
                for rule in part.only:
                    kept = set(f.values) & set(rule.values) if rule.keep == 'only' else set(f.values) - set(rule.values)
                    if f.operator == 'in' and f'{rule.table}.{rule.column}' in f.columns and not kept:
                        raise Unread(f"{part.name} counts only rows where {phrase(rule.column)} is {'' if rule.keep == 'only' else 'not '}{' or '.join(map(str, rule.values))}, so it is never {' or '.join(map(str, f.values))}. Ask for another measure, such as the total {phrase(part.column or part.table)}.")
        return merged

    def reaches(self, metric, columns):
        if metric.kind == 'elapsed' and metric.first:
            return reach(self.catalog, counted_table(metric), columns)
        if metric.kind in ('returning', 'first'):
            start = metric.start.split('.')[0] if metric.start and metric.start != 'first' else route(self.catalog, metric.table, metric.table) is None
            table = start or next((parent for pairs, parent in self.parents(metric.table) if pairs[0][0] == metric.column), metric.table)
            return reach(self.catalog, table, columns)
        if reach(self.catalog, metric.table, columns):
            return True
        if metric.kind == 'count_distinct' and any(route(self.catalog, t, metric.table) is not None and reach(self.catalog, t, columns) for t in self.catalog.tables if t != metric.table):
            return True
        return bool(metric.detail) and self.reaches(self.known[metric.detail], columns)

    def read(self):
        """The plan, or None when this question uses nothing that is defined here and continues nothing."""
        self.reset = bool(self.grab(RESET))
        if self.reset:
            self.previous = None
            self.known.local = {}
        if (plan := read_together(self)):
            return plan
        plan = self.read_one()
        if plan and plan.show == 'share' and plan.threshold and any(re.match(rf'\s*(?:the |our |all )?{re.escape(singular(phrase(x.name)))}s?\b', self.whole_text[self.share_at:]) for x in plan.splits):
            split = plan.splits[0].name.lower()
            raise Unread(f'I can work out what share of the rows in a table pass a limit, but {split} is a value, not a table. Ask for {self.name(plan.metrics)} by {split} instead.', 'unsupported')
        if plan and not self.follows and (other := missed(self, plan)):
            raise Unread(f'I read {self.name(plan.metrics)}, but could not put "{other}" beside it. Ask for them one at a time.', 'unclear', [self.known[m].name for m in plan.metrics if m in self.known.metrics])
        if plan and not self.follows and crossed(self, plan):
            raise Unread('Each measure here has a condition of its own, and one answer applies every condition to both. Ask for them one at a time.')
        return plan

    def read_one(self):
        self.gross = None
        self.find_metrics()
        read_elapsed(self)
        self.gross_and_net()
        self.head()
        self.side_by_side()
        defined = self.defined = bool(self.metrics) or bool(self.phrases([(p, s.name) for s in self.known.segments for p in (s.name, *s.also_called)]))
        self.refuse()
        self.metric_words()
        self.kinds_counted()
        self.combine()
        self.comparisons()
        self.numbers()
        self.find_periods()
        self.find_filters()
        self.extreme()
        self.common_words()
        self.find_splits()
        for table, start, end, _ in self.asides:
            if not any(s < end and start < e for _, s, e in self.entities):
                self.entities.append((table, start, end))
        self.entities.sort(key=lambda e: e[1])
        self.mentioned = list(self.entities)
        self.exact_number()
        self.find_grain()
        self.find_operations()
        self.find_rank()
        self.spenders()
        if not self.metrics:
            self.verb_measure()
        self.of_each_row()
        self.narrowed()
        words_say = bool(self.previous) and bool(re.search(FOLLOWS, self.whole_text))
        only = self.component(self.metrics[0]) if len(self.metrics) == 1 else None
        if only and only.kind == 'count' and not only.only and self.subject is None and not self.catalog.tables[only.table].foreign_keys:
            self.subject = only.table
        if not self.metrics or only and self.subject == only.table and only.kind == 'count' and not only.only:
            self.never_sold()
            self.bought()
        if not self.metrics:
            self.plain_measure()
        self.worth_of()
        self.defined = defined or self.sure or bool(self.metrics) and self.metrics[0] in self.known.metrics
        bare = bool(self.previous) and self.metrics and not (self.windows or self.filters or self.splits or self.grain or self.related or self.subject) and len(re.findall(r'\w+', self.whole_text)) <= 6 and not re.match(r'\W*(?:what|how|show|which)\b', self.whole_text)
        self.follows = bool(self.previous) and (not self.metrics or words_say or bare)
        if self.metrics and not self.follows and re.match(r'\W*(?:please )?list\b', self.whole_text) and not (self.splits or self.grain) and self.component(self.metrics[0]).kind == 'count' and not self.component(self.metrics[0]).only:
            self.defined = False
            return None  # "List visits from yesterday" asks for the rows.
        if not self.metrics and not self.follows:
            if self.defined or self.known.metrics and not self.entities and (self.rank or self.grain or self.compares) and (self.splits or self.windows or self.grain):
                raise self.no_measure()
            return None
        self.find_related()
        return self.continued() if self.follows else self.fresh()

    def no_measure(self):
        options = []
        split = self.splits[0][0] if self.splits else None
        for m in list(self.known.metrics.values())[:12]:
            if split is None or self.fits(m.id, split.columns):
                options.append(f'{m.name} by {split.name.lower()}' if split else m.name)
        names = ', '.join(m.name.lower() for m in list(self.known.metrics.values())[:4])
        return Unread(f'Say which measure you want, such as {names}.', 'unclear', options[:4])

    def counted_groups(self):
        """ "How many customers have more than 5 completed orders": one number per customer, then a count."""
        if self.subject and self.metrics and self.metrics[0] != f'count:{self.subject}' and self.limits and not self.component(self.metrics[0]).table == self.subject:
            split = next((s for _, s in self.dimension_names() if self.owner_of(s) == self.subject), None)
            if split:
                self.splits = [(split, 0, 0, True, False), *[s for s in self.splits if s[0].name != split.name]]
                self.show = 'group_share' if self.show == 'share' or re.search(r'\b(?:percent(?:age)?|share|proportion|fraction)\b|%', self.whole_text) else 'groups'
                self.entities = [e for e in self.entities if e[0] != self.subject]
                self.grab(r'\bhave|\bhad|\bwith|\bplaced|\bmade')

    def leftovers(self, metrics):
        """Refuse when any word was not used."""
        parts = [self.component(p) for name in metrics for p in self.known_parts(name)]
        for table, start, end in self.entities:
            if re.search(r'(?:\b(?:and|or|plus|by|per|vs|versus|not)|[,&/])\s+(?:the |our |number of |total )*$', self.text[:start]) and not any(r.entity == table for r in self.related):
                continue  # "by revenue and orders" asks for a second measure.
            joined = re.match(r'\s*(?:and|plus|&|versus|vs)\s+(?:the |our |total |average |number of )*', self.text[end:])
            if joined and any(s <= end + joined.end() < e for _, s, e in self.spans) and not any(r.entity == table for r in self.related):
                continue  # So does "total orders and total revenue".
            if all(table == p.table or route(self.catalog, p.table, table) is not None for p in parts) or any(r.entity == table for r in self.related):
                self.take(start, end)
        counted = self.component(metrics[0])
        if self.catalog.tables.get(counted.table or '') and self.catalog.tables[counted.table].foreign_keys or metrics[0] in self.known.metrics:
            own = self.catalog.tables.get(counted.table or '')
            while self.grab(PLACED if not own or own.foreign_keys else ADDED):
                pass
        if self.filters or self.windows or self.follows:
            self.grab(r'\bonly\b')
        rest = self.left()
        if re.search(r'(?<!\d)%', self.text):
            rest = rest or ['%']
        if self.follows and re.search(r'\bnot\b|\bno\b', self.text):
            rest = rest or ['not']
        if rest:
            shown = ' and '.join(f'"{w}"' for w in rest[:3])
            unknown = [w for w in rest if len(w) > 2 and w.isalpha() and w not in ('not', 'without', 'except', 'more', 'less', 'average', 'first', 'last', 'only', 'same', 'new')]
            raise Unread(f'I understood {self.name(metrics)}, but not {shown}. Nothing was left out silently: rephrase that part, or define it for this workspace.', 'unclear', self.simpler(metrics), unknown[:5])

    def simpler(self, metrics):
        name = self.component(metrics[0]).name
        window = next((w.window.label for w in self.windows if w.window.label), None)
        return [f'{name} {window}' if window else name] if metrics[0] in self.known.metrics else []

    def place_limits(self, metrics):
        """What "over 1,000" is about: a number in each row, or the measure of each group."""
        if not self.limits:
            return
        if len(self.limits) > 1:
            raise Unread('Use one "more than" or "less than" condition at a time.')
        operator, value, start, end = self.limits[0]
        if self.elapsed and operator != 'eq' and self.splits and re.fullmatch(rf'(?:[\s{GONE}]|\b(?:is|are|was|were|of|that|which|has|have|had|takes?|took)\b)*', self.text[self.elapsed[1]:start]):
            self.threshold = Threshold(operator=operator, value=value)
            self.grab(rf'(?<={GONE})\s*days?\b')
            return
        columns = [(phrase(c), (t, c)) for t in self.catalog.tables for c in self.number_columns(t)]
        named = [o for o, s, e in self.phrases(columns)]
        table = self.component(metrics[0]).table
        unit = next(((o, s, e) for o, s, e in self.phrases(columns) if o[0] == table and not self.text[end:s].strip()), None)
        if unit and self.component(metrics[0]).kind == 'count' and self.show not in ('groups', 'group_share'):
            (_, column), s, e = unit  # "Visits longer than 30 minutes".
            self.filters.append({'ready': Filter(name=phrase(column).capitalize(), columns=[f'{table}.{column}'], operator=operator, values=[value]), 'start': start, 'end': e})
            self.take(s, e)
            self.grab(r'\b(?:lasted|lasting|lasts|took|taking)\b')
            return
        if self.subject and not named and len(own := self.number_columns(self.subject)) == 1 and self.show not in ('groups', 'group_share'):
            named = [(self.subject, own[0])]
        if named and self.show not in ('groups', 'group_share') and metrics[0] not in self.known.metrics:
            for owner, s, e in self.phrases(columns):
                self.take(s, e)
            place = '.'.join(named[0])
            self.grab(r'\b(?:worth|cost|costs|costing|valued|priced)\b')
            if reach(self.catalog, table, [place]):
                self.filters.append({'ready': Filter(name=phrase(named[0][1]).capitalize(), columns=[place], operator=operator, values=[value]), 'start': start, 'end': end})
                return
        money = [c for c in self.number_columns(table)] if table else []
        money = [c for c in money if {'amount', 'total', 'value', 'price'} & set(words(c))]
        if len(money) == 1 and self.show not in ('groups', 'group_share') and operator != 'eq':
            # "Orders over 1,000", "products that cost more than 200": the amount of each row.
            nouns = [e for _, e in ((s, e) for t, s, e in self.mentioned if t == table)] + [e for _, _, e in self.spans if singular(self.whole_text[:e].split()[-1]) == singular(words(table)[-1])] + ([start] if self.subject == table and not self.mentioned else [])
            if any(e <= start and re.fullmatch(rf'(?:[\s{GONE}]|\b(?:were|was|are|is|that|which|worth|cost|costs|costing|valued|priced|at|had|have|with)\b)*', self.text[e:start]) for e in nouns):
                self.filters.append({'ready': Filter(name=phrase(money[0]).capitalize(), columns=[f'{table}.{money[0]}'], operator=operator, values=[value]), 'start': start, 'end': end})
                while self.grab(r'\b(?:worth|cost|costs|costing|valued|priced)\b'):
                    pass
                return
        if operator == 'eq':
            raise Unread(f'Say what should be exactly {value}, such as "customers with exactly {value} orders".')
        if self.splits or self.grain or self.show in ('groups', 'group_share') or self.follows and self.previous.splits:
            self.threshold = Threshold(operator=operator, value=value)
            return
        raise Unread(f'Say what should be {periods_words(self.limits[0])}, such as "customers with revenue over 1,000".')

    def compare_windows(self, metrics, base=None):
        """(window, compare, compare_as) from the periods found and the words around them."""
        places = [date_place(self.component(p)) for name in metrics for p in self.known_parts(name)]
        found = self.joined([w for w in self.windows if not getattr(w, 'used', False)], places)
        if any(w.bare for w in found) and any(not w.bare for w in found):
            year = next((int(w.window.start[:4]) for w in found if not w.bare and w.window.start), None)
            for i, w in enumerate(found):
                if w.bare and year:
                    again = periods.find(self.whole_text[w.start:w.end], self.today, year)[0]
                    again.start, again.end, again.back, again.relative = w.start, w.end, w.back, w.relative
                    found[i] = again
        if self.compares and len(found) == 1 and found[0].ends and not base:
            a, b = found[0].ends
            if a.start and b.start and found[0].bare is None:
                early, late = sorted((a, b), key=lambda w: w.start)
                return late, early, 'previous' if periods.previous(late).start == early.start and periods.previous(late).end == early.end else 'fixed'
        if len(found) > 2 or len(found) == 2 and not self.compares:
            raise Unread('I found more than one period. Ask for one, or say which two to compare.')
        settled = [self.settle(w, places) for w in found]
        if len(found) == 2:
            now, other = settled
            if (now.label or '').endswith(' to date'):
                self.grab(r'\bsame (?:period|days|point|time|stretch)\b')
            if found[1].back and (found[1].back[1] == 1 or found[1].back):
                return now, *self.before(now, found[1])
            if found[0].back and not found[1].relative and found[0].start < found[1].start:
                return now, other, 'fixed'
            return now, other, 'fixed'
        if base is not None and len(found) == 1 and self.compares and not self.compare_as:
            if base.window is None:
                raise Unread('Say which period to compare it with, and which period it should cover.')
            if found[0].back:
                return base.window, *self.before(base.window, found[0])
            return base.window, settled[0], 'fixed'
        window = settled[0] if settled else base.window if base else None
        if base is None and len(found) == 1 and self.compares and not self.compare_as and not self.average and re.search(r'\b(?:versus|vs\.?|against|compared? (?:to|with)|relative to|than|from)\s*(?:the\s+)?$', self.whole_text[:found[0].start]):
            said, name = self.original[found[0].start:found[0].end], self.component(metrics[0]).name
            now = {'last': 'this'}.get(said.split()[0].lower())
            options = [f"{name} {now} {' '.join(said.split()[1:])} vs {said}"] if now and len(said.split()) == 2 else []
            if window and window.start and window.end:
                options.append(f"{name}{'' if said.split()[0].lower() in ('last', 'this', 'yesterday', 'today') else ' in'} {said} vs {periods.previous(window).label}")
            raise Unread(f'Say which period to compare with {said}. If the current one is not over yet, the two will not have the same number of days.', 'unclear', options)
        try:
            if self.average:
                count, unit = self.average
                if window is None:
                    raise Unread('Say which period to compare with that average.')
                from app.query_engine.analysis import shift
                measure, size = periods.size_of(unit)
                if (measure, size) != (window.unit, window.size):
                    raise Unread(f'The average is per {unit}, so compare it with one {unit}.')
                return window, periods.days(date.fromisoformat(shift(window.start, measure, -size * count)), date.fromisoformat(window.start), f'the {count} {unit}s before', measure, size * count), 'fixed'
            if self.compare_as and window is not None:
                if self.compare_unit and self.grain is None:
                    unit, size = periods.size_of(self.compare_unit)
                    if (unit, size) != (window.unit, window.size):
                        self.grain, self.show = self.compare_unit, 'growth'
                        return window, None, None
                if self.grain and self.compare_as == 'previous':
                    self.show = 'growth'
                    return window, None, None
                return window, periods.year_before(window) if self.compare_as == 'year' else periods.previous(window), self.compare_as
        except PeriodError as exc:
            raise Unread(str(exc)) from exc
        return window, None, None

    def joined(self, found, places):
        """ "January and February 2026" is one period when nothing asks to compare the two."""
        if self.compares or len(found) < 2 or not any(w.bare for w in found) or not all(re.fullmatch(r'[\s,]*(?:and|&|plus|to|through)?\s*', self.whole_text[a.end:b.start]) for a, b in zip(found, found[1:])):
            return found
        year = next((int(w.window.start[:4]) for w in reversed(found) if not w.bare and w.window.start), None)
        windows = [periods.find(self.whole_text[w.start:w.end], self.today, year)[0].window if w.bare and year else self.settle(w, places) for w in found]
        if any(a.end != b.start or not a.start for a, b in zip(windows, windows[1:])):
            raise Unread('Those periods are not next to each other. Ask for one at a time, or say which two to compare.')
        first, last = windows[0], windows[-1]
        whole = periods.days(date.fromisoformat(first.start), date.fromisoformat(last.end) if last.end else None, self.original[found[0].start:found[-1].end])
        if all(w.unit == first.unit for w in windows):
            whole.unit, whole.size = first.unit, sum(w.size for w in windows)
        self.readings.append((whole.label, 'both together, as one period'))
        kept = found[0]
        kept.window, kept.bare, kept.end = whole, None, found[-1].end
        return [kept]

    def before(self, now, found):
        """ "the previous quarter" beside another period means the quarter before that one."""
        unit, count = found.back
        size = periods.size_of(unit, count)
        try:
            if (now.label or '').endswith(' to date') and count == 1:
                return self.as_far(now, unit), 'fixed'
            if (now.unit, now.size) == size or now.size == 0:
                return periods.previous(now), 'previous'
            if unit == 'year' and count == 1 and now.unit == 'month' and now.size < 12:
                return periods.year_before(now), 'year'
        except PeriodError as exc:
            raise Unread(str(exc)) from exc
        raise Unread(f'The two periods have different lengths. Compare {now.label or "it"} with a period of the same length.')

    def as_far(self, now, unit):
        """The first days of the period before, up to the day of it that this one has reached."""
        from app.query_engine.analysis import shift
        if unit != now.label.split()[0] and unit != 'year':
            raise Unread(f'Compare {now.label} with the {now.label.split()[0]} before it, or with last year.')
        measure, size = periods.size_of(unit)
        start = shift(now.start, measure, -size)
        end = min(shift(now.end, measure, -size), now.start)
        return periods.days(date.fromisoformat(start), date.fromisoformat(end), periods.describe(start, end))

    @staticmethod
    def earlier(window):
        try:
            return periods.previous(window)
        except PeriodError as exc:
            raise Unread(str(exc)) from exc

    def settle_change(self, metrics, window, compare, named):
        """Words such as "growth" need two periods. Decide which, or ask."""
        wants = self.rank and self.rank.by != 'value' or named
        if compare or self.show == 'growth' or not wants:
            return window, compare, None
        name = self.name(metrics)
        if self.compare_unit and window is None:
            self.grain, self.show = self.grain or self.compare_unit, 'growth'
            return window, None, None
        if self.grain:
            self.show = 'growth'
            return window, None, None
        if window is not None and window.start and window.end:
            before = periods.previous(window)
            self.readings.append(('change', f'compared with the period before, {before.label}'))
            return window, before, 'previous'
        if re.search(r'\bhow (?:has|have|did|does)\b', self.whole_text) and not self.rank:
            self.grain = 'month'
            self.readings.append(('changed', 'shown by month'))
            return window, None, None
        raise Unread(f'Say which two periods to compare for {name}, such as "this quarter vs last quarter", or ask for it by month.', 'unclear',
            [f'{self.component(metrics[0]).name} this month vs last month', f'{self.component(metrics[0]).name} last quarter vs the previous quarter', f'{self.component(metrics[0]).name} by month'] if metrics[0] in self.known.metrics else [])

    def mentions_change(self):
        return bool(re.search(rf'\b(?:changed?|{UP}|{DOWN})\b|\bup or down\b|\b(?:go|went|gone) (?:up|down)\b|{HIGHER}', self.whole_text))

    def per_record(self, metric):
        """The "per order" of "revenue per order", where orders have only a number. A list of them is "by order"."""
        if metric.kind != 'sum' or self.rank and len(self.splits) == 1:
            return None
        for split in self.splits:
            table = self.owner_of(split[0])
            if table and not split[3] and any(start == split[1] and re.search(r'\bper\s+$', before) for start, _, before in self.taken):
                column = split[0].columns[0].split('.')[1]
                if any(c.primary_key and c.name == column for c in self.catalog.tables[table].columns):
                    return split
        return None

    def per_own_record(self, metrics):
        """ "Revenue per order" is one average, when the revenue is on the orders themselves."""
        metric = self.component(metrics[0]) if len(metrics) == 1 else None
        split = metric and self.per_record(metric)
        if not split:
            return metrics
        name = split[0].name.lower()
        if self.owner_of(split[0]) != metric.table:
            raise Unread(f'"Per {name}" here means a division. Define it as a metric, saying which {phrase(self.owner_of(split[0]))} count, or ask for a total by {name}.')
        self.defined = True  # The planner for plain tables would list every one.
        self.splits.remove(split)
        self.taken = [t for t in self.taken if t[0] != split[1]]
        word = self.grab(r'\b(?:average|avg|mean|median)\b')
        whole = lambda m: m.kind == 'count' and m.table == metric.table and m.only == metric.only
        defined = [m for m in self.known.metrics.values() if m.kind == 'ratio' and m.of == metric.id and whole(self.known[m.by]) and not m.by_all_dates]
        if len(defined) == 1 and not (word and word[0] == 'median'):
            chosen = defined[0].id
        else:
            chosen = self.over_rows(metric, 'median' if word and word[0] == 'median' else 'average')
        self.readings.append((f'per {name}', f'{self.component(chosen).name.lower()}; ask "by {name}" for a list'))
        return [chosen]

    def per_person(self):
        """ "revenue per user by country" is a division, and what it divides by has to be defined."""
        words = [t for t in self.taken if re.search(r'\b(?:per|for each)\s+$', t[2])]
        for start, end, _ in words:
            split = next(s for s in self.splits if s[1] == start)
            if self.owner_of(split[0]) and not split[4] and (len(self.splits) > 1 or re.search(r'\b(?:average|avg|mean)\b', self.whole_text)):
                raise Unread(f'"Per {split[0].name.lower()}" here means a division. Define it as a metric, saying which {phrase(self.owner_of(split[0]))} count, or ask for a total by {split[0].name.lower()}.')

    def shape_rank(self, splits):
        if not self.rank:
            return None
        rank = self.rank
        if rank.limit is None and re.search(r'\b(?:sort|order|rank)(?:ed)?\b.*\b(?:first|to|by)\b|\b(?:sort|order|rank) (?:it|them|that|this|these)\b', self.whole_text) and (splits or self.grain):
            self.grab(r'\bfirst\b')
            return rank  # Another order, with every row kept.
        if not splits and not self.grain:
            raise Unread(f'Say what to rank, such as "which region" or "top 5 products".')
        if rank.limit is None:
            single = not self.splits and self.grain or self.splits and not self.splits[-1][3] or not self.splits
            rank = rank.model_copy(update={'limit': 1 if single else 10})
        if self.within:
            rank = rank.model_copy(update={'within': self.within})
        return rank

    def fresh(self):
        self.counted_groups()
        self.metrics = self.per_own_record(self.metrics)
        self.per_person()
        self.signups()
        self.attached_dates()
        check_period(self)
        self.population_dates()
        self.newcomers()
        self.place_limits(self.metrics)
        metrics = self.metrics
        if self.show == 'share':
            self.share_from = self.spans[0][2] if self.spans else self.share_at
            for r in self.related:
                r.part = True
        window, compare, compare_as = self.compare_windows(metrics)
        window, compare, again = self.settle_change(metrics, window, compare, self.mentions_change() and not self.average)
        compare_as = again or compare_as
        if not compare and self.show != 'growth':
            self.against(self.choose_filters(metrics))
        if self.compares and not compare and self.show != 'growth' and re.search(r'\bcompar|\bvs\b|\bversus\b', self.whole_text) and not self.splits:
            raise Unread('Say which two things to compare, such as two periods, or a measure by region.')
        filters = self.choose_filters(metrics)
        splits = list({s[0].name: s[0] for s in self.splits}.values())
        if self.show == 'share' and self.rank and self.rank.limit and len(splits) == 1:
            self.show = 'top_share'
            rank = self.rank
        else:
            rank = self.shape_rank(splits)
        if self.show == 'share' and not splits and not any(f.part for f in filters) and not any(r.part for r in self.related):
            raise Unread('Say which part you want the share of, such as "what share of revenue came from enterprise customers".')
        if self.show == 'running' and not self.grain:
            self.grain = 'month'
            self.readings.append(('running total', 'by month'))
        window = self.default_period(metrics, window, compare)
        self.leftovers(metrics)
        return Analysis(metrics=metrics, local=self.locals(metrics), splits=splits[:3], grain=self.grain, filters=filters, related=self.related, window=window, compare=compare, compare_as=compare_as,
            compare_average=self.average[0] if self.average else None, show=self.show or 'value', percent_first=self.wants_percent(compare), rank=rank, threshold=self.threshold)

    def wants_percent(self, compare):
        return bool(compare) and bool(re.search(r'\bgrowth\b|\bpercent(?:age)? change\b|\bgrowth rate\b|\bhow much did \w+ grow', self.whole_text)) and not self.rank

    def default_period(self, metrics, window, compare):
        """A metric such as "active customers" says which period it means when none is given."""
        if window or compare or self.grain:
            return window
        first = self.component(metrics[0])
        part = first if first.default_days else self.component(first.of) if first.kind == 'ratio' and first.by_all_dates else None
        if part is None or not part.default_days:
            return window
        self.readings.append((first.name.lower(), f'the last {part.default_days} days, the default in its definition'))
        return periods.find(f'last {part.default_days} days', self.today)[0].window

    def locals(self, metrics):
        found, queue = [], list(metrics)
        while queue:
            m = self.local.get(queue.pop()) or None
            if m and m not in found:
                found.append(m)
                queue += [x for x in (m.of, m.by, m.minus) if x]
        for name in metrics:
            if name in self.known.local and self.known.local[name] not in found:
                found.append(self.known.local[name])
        return found

    def continued(self):
        """Edit the plan of the answer before. What the new question does not mention stays."""
        old = self.previous
        plan = old.model_copy(deep=True)
        text = self.whole_text
        metrics = self.metrics or old.metrics
        if self.metrics:
            self.known.local = {}
        for name in metrics:
            if name in {m.id for m in old.local} and name not in self.local:
                self.local[name] = next(m for m in old.local if m.id == name)
        for m in old.local:
            self.known.local.setdefault(m.id, m)
        metrics = self.per_own_record(metrics)
        self.signups()
        self.place_limits(metrics)
        if self.moved:
            unit = self.moved[0]
            back = SimpleNamespace(back=(unit, 1)) if unit else None
            window = self.before(old.window, back)[0] if back else self.earlier(old.window)
            compare, compare_as = None, None
        elif len(self.windows) == 1 and self.windows[0].back and not self.compares and re.search(r'\bprevious|\bprior|\bbefore\b', text[self.windows[0].start:self.windows[0].end]) and old.window:
            # "And the previous quarter?" counts back from the period just shown.
            window = self.before(old.window, self.windows[0])[0]
            compare, compare_as = None, None
        else:
            window, compare, compare_as = self.compare_windows(metrics, old)
        self.show = self.show or None
        named = self.rank and self.rank.by != 'value'
        if named and not compare and not (old.compare and not self.windows):
            window, compare, again = self.settle_change(metrics, window, compare, True)
            compare_as = again or compare_as
        plan.metrics, plan.local = list(metrics), self.locals(metrics)
        if window != old.window and not compare and old.compare and not self.metrics and old.compare_as in ('previous', 'year') and window is not None and window.start and window.end:
            compare, compare_as = periods.previous(window) if old.compare_as == 'previous' else periods.year_before(window), old.compare_as
        elif not compare and window == old.window and not (self.metrics and self.windows):
            compare, compare_as = old.compare, old.compare_as
        plan.window, plan.compare, plan.compare_as = window, compare, compare_as
        plan.compare_average = None
        filters = self.choose_filters(metrics)
        adding = bool(re.search(r'\b(?:also|too|as well|add|include|including|plus)\b', text))
        for split in self.dropped:
            plan.filters = [f for f in plan.filters if f.name != split.name]
            if split.name in {s.name for s in plan.splits}:
                plan.rank = plan.threshold = None  # "Back to all regions".
        for f in filters:
            mine = [o for o in plan.filters if o.name == f.name]
            keep = [o for o in plan.filters if o.name != f.name]
            if f.operator == 'not_in' and mine and mine[0].operator == 'in' and set(mine[0].values) - set(f.values):
                f = mine[0].model_copy(update={'values': [v for v in mine[0].values if v not in f.values]})
            elif f.operator == 'in' and adding and mine and mine[0].operator == 'in':
                f = f.model_copy(update={'values': list(dict.fromkeys([*mine[0].values, *f.values]))})
            elif f.operator == 'not_in' and mine and mine[0].operator == 'not_in':
                f = f.model_copy(update={'values': list(dict.fromkeys([*mine[0].values, *f.values]))})
            plan.filters = [*keep, f]
        for r in self.related:
            plan.related = [o for o in plan.related if (o.entity, o.table) != (r.entity, r.table)] + [r]
        splits = list({s[0].name: s[0] for s in self.splits}.values())
        more = bool(re.search(r'\b(?:further|also|too|as well|and (?:also )?by|and also|then by)\b', text))
        if splits and self.rank and [s.name for s in splits] == [s.name for s in plan.splits]:
            pass
        elif splits:
            plan.splits = [*plan.splits, *[s for s in splits if s.name not in {p.name for p in plan.splits}]][:3] if more else splits
            plan.rank, plan.threshold = None, None
            if not (more or self.grain) and plan.grain and re.search(r'\binstead\b', text):
                plan.grain = None
        if self.grain:
            if plan.splits and not splits and re.search(r'\binstead\b', text) and not old.grain:
                plan.splits = []
            plan.grain, plan.rank = self.grain, None
        if self.show:
            plan.show = self.show
            if self.show == 'share':
                for f in plan.filters:
                    f.part = f.name in {n.name for n in filters}
        elif plan.show in ('groups', 'group_share', 'top_share', 'mean') and (self.metrics or splits or self.grain):
            plan.show = 'value'
        if plan.compare and not old.compare:
            plan.rank, plan.threshold = None, None
        if self.rank:
            self.grain = plan.grain
            limit = self.rank.limit
            shaped = self.shape_rank(plan.splits)
            plan.rank = shaped if shaped is self.rank else shaped.model_copy(update={'limit': limit or (1 if not re.search(r'\bones\b', text) else 10)})
            plan.threshold = None
        if self.threshold:
            plan.threshold = self.threshold
        plan.percent_first = self.wants_percent(plan.compare) and not plan.splits
        if plan.compare and plan.grain:
            if self.grain and not (self.compares and self.windows):
                plan.compare, plan.compare_as = None, None
            else:
                plan.grain = None
        plan.window = self.default_period(metrics, plan.window, plan.compare)
        if plan.window is None and plan.compare is None and plan.grain is None:
            pass
        if plan == old and not self.reset:
            raise Unread('I could not tell what to change. Name a period, a filter, a group or another measure.' if not self.left() else f'''I could not tell what to change from "{' '.join(self.left()[:4])}". Name a period, a filter, a group or another measure.''', 'unclear', [], [w for w in self.left() if len(w) > 2][:5])
        self.leftovers(metrics)
        return Analysis.model_validate(plan.model_dump())


def periods_words(limit):
    operator, value = limit[0], limit[1]
    return f"{ {'gt': 'more than', 'gte': 'at least', 'lt': 'less than', 'lte': 'at most', 'eq': 'exactly'}[operator]} {value:,}"


def from_composition(plan, catalog, known):
    """The analysis plan of an answer made by the schema planner, so that it can be followed up."""
    if plan is None or plan.measure is None or plan.existence or plan.activity or plan.distinct or len(plan.dates) > 1 or len(plan.ranking) > 1:
        return None
    measure = plan.measure
    kind = {'count': 'count_distinct' if measure.distinct else 'count'}.get(measure.function, measure.function)
    if kind != 'count' and measure.field is None or kind == 'count' and measure.field is not None and not measure.distinct:
        return None
    table = measure.field.table if measure.field else plan.entity
    column = measure.field.column if measure.field else None
    window = date_column = None
    if plan.dates:
        d = plan.dates[0]
        if not d.start_inclusive or d.end_inclusive or any(v and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', v) for v in (d.start, d.end)):
            return None
        window = periods.days(date.fromisoformat(d.start) if d.start else None, date.fromisoformat(d.end) if d.end else None, '')
        if window.start and window.end:
            window.label = periods.describe(window.start, window.end)
            if window.start[8:] == window.end[8:]:
                window.unit, window.size = 'month', (int(window.end[:4]) - int(window.start[:4])) * 12 + int(window.end[5:7]) - int(window.start[5:7])
        date_column = d.field.column if d.field.table == table else f'{d.field.table}.{d.field.column}'
    dimension = lambda place: next(((d.name, d.columns) for d in known.dimensions if place in d.columns), (phrase(place.split('.', 1)[1]).capitalize(), [place]))
    splits, grain = [], None
    for g in plan.groupings:
        place = f'{g.field.table}.{g.field.column}'
        if g.grain:
            grain = g.grain
            date_column = date_column or (g.field.column if g.field.table == table else place)
        else:
            splits.append(Split(name=dimension(place)[0], columns=dimension(place)[1]))
    if date_column is None:
        from app.query_engine.compositional import CoverageError, date_field
        try:
            date_column = date_field(catalog, table).column
        except CoverageError:
            pass
    filters = []
    for f in plan.filters:
        title, places = dimension(f'{f.field.table}.{f.field.column}')
        operator, values = {'eq': ('in', [f.value]), 'ne': ('not_in', [f.value]), 'is_null': ('in', [None]), 'not_null': ('not_in', [None]), 'in': ('in', f.values), 'not_in': ('not_in', f.values)}.get(f.operator, (f.operator, [f.value]))
        filters.append(Filter(name=title, columns=places, operator=operator, values=values))
    rank = None
    if plan.ranking:
        if plan.ranking[0].field is not None:
            return None
        rank = Rank(descending=plan.ranking[0].descending, limit=plan.limit if plan.limit <= 1000 else None)
    noun = phrase(column or table)
    title = {'count': noun.capitalize(), 'count_distinct': f'Different {noun}', 'sum': 'Total' if noun == 'total' else f'Total {noun}', 'average': f'Average {noun}', 'max': f'Highest {noun}', 'min': f'Lowest {noun}'}[kind]
    metric = Metric(id=f'{kind}:{table}' + (f'.{column}' if column else ''), name=title, kind=kind, table=table, column=column, date=date_column, description=f'{title}, over the rows of {phrase(table)}.')
    same = known.same_as(metric)
    try:
        return Analysis(metrics=[same.id], local=[metric] if same is metric else [], splits=splits, grain=grain, filters=filters, window=window, rank=rank)
    except ValueError:
        return None
