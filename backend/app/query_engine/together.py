"""Two or more measures in one question: "average order value and number of refunds by month in 2026".

Each measure is read as a question of its own, with everything the question says around them. They are
shown side by side only when both readings agree on every group, filter and period. Nothing is joined
row by row: each measure is worked out alone, so neither can repeat the rows of the other.
"""
import re

from app.query_engine.contracts import DefinitionError

JOINED = re.compile(r'\s*(?:,\s*(?:and|plus)\b|,|&|\+|\b(?:and|plus|as well as|along with|together with)\b)\s*(?:also\s+)?(?:the\s+|our\s+)?')
COUNTED = r'(?:total\s+)?(?:number|count) of|how many'
MEASURED = re.compile(rf'(?:{COUNTED}|average|avg|mean|median|total|sum of|highest|largest|biggest|lowest|smallest|maximum|minimum)\b')
MISSED = re.compile(rf'(?:&|\+|\b(?:and|plus|as well as|along with|together with))\s+(?:also\s+)?(?:the\s+|our\s+)?((?:{COUNTED}|average|avg|mean|median)\s+[\w ]+)')
SAME = ('splits', 'grain', 'filters', 'related', 'window', 'compare', 'compare_as', 'compare_average', 'percent_first')


def alone(reader, question):
    """The plan of one part, or None when it is not a plain figure."""
    from app.query_engine.reading import Unread
    part = type(reader)(question, reader.catalog, reader.known, reader.today, None, reader.years)
    try:
        plan = part.read()
    except (Unread, DefinitionError):
        return None
    if plan is None or plan.show != 'value' or plan.rank or plan.threshold:
        return None
    return plan, part.readings


def read_together(reader):
    """The plan that shows every measure, or None when the question names one, or they cannot be told apart."""
    text = reader.text
    tables = [(s, e) for _, s, e in reader.phrases([(n, t) for n, t in reader.table_names()])]
    # "How many customers and orders do we have": both are counted.
    counted = re.match(rf'\W*(?:(?:what is |show me |give me )?(?:the )?(?:{COUNTED})\s+)', text)
    for m in JOINED.finditer(text):
        rest = text[m.end():]
        named = [e for _, s, e in reader.phrases([(p, d.id) for d in reader.known.metrics.values() for p in (d.name, *d.also_called)]) if s == m.end()]
        both = counted and any(s == counted.end() and e == m.start() for s, e in tables) and any(s == m.end() for s, _ in tables)
        if not m.start() or not rest or not (named or both or MEASURED.match(rest)):
            continue
        # "In 2026, revenue and refunds": what comes before the comma is about both.
        opening = re.match(r'\s*(?:in|for|during|by|over|since|last|this|from)\b[^,]*,\s*', text)
        opening = reader.original[:opening.end()] if opening and opening.end() < m.start() else ''
        # Where the second measure ends is not known, so every place is tried, longest first.
        for end in sorted({len(text.rstrip(' ?.!')), *[m.end() + w.start() for w in re.finditer(r'\s+(?=[\w(])|(?=,)', rest)]}, reverse=True):
            if end <= m.end():
                continue
            tail = reader.original[end:]
            second = alone(reader, f'{opening}{"how many " * bool(both)}{reader.original[m.end():end]}{tail}') if end == len(text.rstrip(' ?.!')) or tail.strip() else None
            first = second and alone(reader, f'{reader.original[:m.start()]}{tail}')
            if not first or any(getattr(first[0], f) != getattr(second[0], f) for f in SAME):
                continue
            names = list(dict.fromkeys([*first[0].metrics, *second[0].metrics]))
            if len(names) < 2 or len(names) > 4:
                continue
            local = {x.id: x for x in [*first[0].local, *second[0].local]}
            reader.readings = list(dict.fromkeys([*first[1], *second[1]]))
            reader.metrics, reader.local = names, local
            reader.defined, reader.follows = True, False
            return first[0].model_copy(update={'metrics': names, 'local': list(local.values())})
    return None


def crossed(reader, plan):
    """ "Revenue in the East and average order value in the West": each measure has its own condition, so they are two questions."""
    if len(plan.metrics) < 2 or len(reader.spans) < 2:
        return False
    (_, _, first), (_, start, second) = reader.spans[0], reader.spans[-1]
    placed = [f for f in reader.filters if 'start' in f and 'owners' in f]
    inner = [f for f in placed if first <= f['start'] < start]
    after = [f for f in placed if f['start'] >= second]
    return bool({o for f in inner for o in f['owners']} & {o for f in after for o in f['owners']})


def missed(reader, plan):
    """A second measure that was asked for and is not in the plan: "average order value and number of widgets"."""
    m = MISSED.search(reader.whole_text)
    if m and len(plan.metrics) == 1 and plan.show not in ('groups', 'top_share') and not plan.related and not plan.threshold and m.start():
        return reader.original[m.start(1):m.end(1)].strip()
    return None
