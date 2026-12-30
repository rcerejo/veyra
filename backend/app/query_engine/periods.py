"""Finding periods in a question and turning them into whole-day windows.

The rules are the same everywhere and shown with each answer: "last month" is the previous whole
calendar month, "last 30 days" are the 30 days before today, weeks start on Monday, and the end
of a window is never included.
"""
from dataclasses import dataclass
from datetime import date, timedelta
import re

from app.query_engine.planner import MONTHS as FULL
from app.query_engine.semantic import months_from
from app.schemas.analysis import Window

MONTHS = {**FULL, **{name[:3]: number for name, number in FULL.items()}, 'sept': 9}
NUMBERS = {w: i for i, w in enumerate('zero one two three four five six seven eight nine ten eleven twelve'.split())}
MONTH = '|'.join(sorted(MONTHS, key=len, reverse=True))
UNIT = 'day|week|month|quarter|year'
YEAR = r'(?:19|20)\d{2}'
ORDINAL = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, '1st': 1, '2nd': 2, '3rd': 3, '4th': 4}


class PeriodError(ValueError):
    pass


@dataclass
class Found:
    window: Window
    start: int
    end: int
    # A month or quarter named without its year: ('month', 3).
    bare: tuple | None = None
    relative: bool = False  # Its position depends on today.
    ends: tuple | None = None  # The two periods of "from A to B".
    back: tuple | None = None  # "the previous quarter": can also mean the one before another period.


def days(start, end, label, unit='day', size=0):
    if start and end and start >= end:
        raise PeriodError('That period ends before it starts.')
    size = size or ((end - start).days if start and end else 0)
    return Window(start=start and start.isoformat(), end=end and end.isoformat(), label=label, unit=unit, size=size)


def first_of(unit, day):
    return {'day': day, 'week': day - timedelta(days=day.weekday()), 'month': day.replace(day=1), 'quarter': day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1), 'year': day.replace(month=1, day=1)}[unit]


def step(unit, day, count):
    return day + timedelta(days=count * {'day': 1, 'week': 7}[unit]) if unit in ('day', 'week') else months_from(day, count * {'month': 1, 'quarter': 3, 'year': 12}[unit])


def size_of(unit, count=1):
    return ('day', count * {'day': 1, 'week': 7}[unit]) if unit in ('day', 'week') else ('month', count * {'month': 1, 'quarter': 3, 'year': 12}[unit])


def month_window(year, month, count=1, label=None):
    start = date(year, month, 1)
    return days(start, months_from(start, count), label or (start.strftime('%B %Y') if count == 1 else f'Q{(month + 2) // 3} {year}'), 'month', count)


def year_window(year):
    return days(date(year, 1, 1), date(year + 1, 1, 1), str(year), 'month', 12)


def exact(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        raise PeriodError(f'{year}-{month:02d}-{day:02d} is not a date in the calendar.') from None


def one_day(day):
    return days(day, day + timedelta(days=1), day.isoformat())


def previous(window, back=1):
    """The period of the same length just before."""
    if not window.start or not window.end:
        raise PeriodError('The period before needs a period with a start and an end.')
    from app.query_engine.analysis import shift
    count = -window.size * back
    start, end = shift(window.start, window.unit, count), shift(window.end, window.unit, count)
    return Window(start=start, end=end, label=describe(start, end), unit=window.unit, size=window.size)


def year_before(window):
    if not window.start or not window.end:
        raise PeriodError('The same period a year earlier needs a period with a start and an end.')
    from app.query_engine.analysis import shift
    start, end = shift(window.start, 'month', -12), shift(window.end, 'month', -12)
    return Window(start=start, end=end, label=describe(start, end), unit=window.unit, size=window.size)


def describe(start, end):
    """A short name for a window, when it is a whole calendar period."""
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if a.day == 1:
        if a.month == 1 and b == date(a.year + 1, 1, 1):
            return str(a.year)
        if a.month % 3 == 1 and b == months_from(a, 3):
            return f'Q{(a.month + 2) // 3} {a.year}'
        if b == months_from(a, 1):
            return a.strftime('%B %Y')
    return f'{start} to {(b - timedelta(days=1)).isoformat()}'


def point(text, today, year=None):
    """One named period at the start of the text: (window, length, bare). None if there is none."""
    def got(match, window, bare=None):
        return window, match.end(), bare
    if m := re.match(rf'((?:{MONTH})\.?|q[1-4]|(?:{"|".join(ORDINAL)}) quarter|h[12]|(?:first|second) half)\s+(?:of\s+|in\s+)?(last|this) year\b', text):
        return point(f'{m[1]} {today.year - (m[2] == "last")}', today)[0], m.end(), None
    if m := re.match(rf'({YEAR})-(\d{{1,2}})-(\d{{1,2}})(?!\d)', text):
        return got(m, one_day(exact(*map(int, m.groups()))))
    if m := re.match(rf'({YEAR})-(\d{{2}})(?![\d-])', text):
        if not 1 <= int(m[2]) <= 12:
            raise PeriodError(f'{m[0]} is not a month in the calendar.')
        return got(m, month_window(int(m[1]), int(m[2])))
    if m := re.match(rf'({MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?!\d)(?:,?\s+({YEAR}))?\b', text) or re.match(rf'()(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH})\.?(?:,?\s+({YEAR}))?\b', text):
        name, day, stated = (m[1], m[2], m[3]) if m[1] else (m[3], m[2], m[4])
        chosen = int(stated) if stated else year
        if chosen is None:
            return got(m, one_day(exact(today.year, MONTHS[name], int(day))), ('day', MONTHS[name], int(day)))
        return got(m, one_day(exact(chosen, MONTHS[name], int(day))))
    if m := re.match(rf'({MONTH})\.?(?:,?\s+(?:of\s+)?({YEAR}))?\b', text):
        chosen = int(m[2]) if m[2] else year
        return got(m, month_window(chosen or today.year, MONTHS[m[1]]), None if chosen else ('month', MONTHS[m[1]]))
    if m := re.match(rf'(?:q([1-4])|({"|".join(ORDINAL)}) quarter)(?:\s+(?:of\s+|in\s+)?({YEAR}))?\b', text) or re.match(rf'()()({YEAR})\s*-?q([1-4])\b', text):
        number = int(m[4]) if m.re.groups == 4 else int(m[1]) if m[1] else ORDINAL[m[2]]
        chosen = int(m[3]) if m[3] else year
        return got(m, month_window(chosen or today.year, number * 3 - 2, 3), None if chosen else ('quarter', number))
    if m := re.match(rf'(?:h([12])|(first|second) half)(?:\s+(?:of\s+)?({YEAR}))?\b', text):
        number = int(m[1]) if m[1] else ORDINAL[m[2]]
        chosen = int(m[3]) if m[3] else year
        start = date(chosen or today.year, number * 6 - 5, 1)
        return got(m, days(start, months_from(start, 6), f'{"first" if number == 1 else "second"} half of {start.year}', 'month', 6), None if chosen else ('half', number))
    if m := re.match(rf'({YEAR})\b(?!-)', text):
        return got(m, year_window(int(m[1])))
    if m := re.match(r'(today|yesterday)\b', text):
        return got(m, one_day(today - timedelta(days=m[1] == 'yesterday')).model_copy(update={'label': m[1]}))
    return None


def find(text, today, year=None):
    """Every period named in the text, in order. The text must be lowercase."""
    found, at = [], 0
    count = rf'(\d{{1,4}}|{"|".join(NUMBERS)})'
    while at < len(text):
        if at and re.match(r'[\w-]', text[at - 1]) or not re.match(r'[a-z0-9]', text[at]):
            at += 1
            continue
        rest = text[at:]
        item = None
        if m := re.match(rf'(?:the\s+)?(?:last|past|previous|prior|preceding|trailing)\s+{count}\s+(?:full\s+|whole\s+|calendar\s+)?({UNIT})s?\b', rest):
            number, unit = NUMBERS.get(m[1]) if m[1] in NUMBERS else int(m[1]), m[2]
            if not 1 <= number <= 3660:
                raise PeriodError(f'"{m[0]}" is not a period. Use between 1 and 3660 days.')
            item = Found(days(step(unit, today, -number), today, f'last {number} {unit}s', *size_of(unit, number)), at, at + m.end(), relative=True, back=(unit, number))
        elif m := re.match(rf'(?:(?:this |the )?({UNIT})[ -]to[ -]date|(y|q|m)td)\b', rest):
            unit = m[1] or {'y': 'year', 'q': 'quarter', 'm': 'month'}[m[2]]
            item = Found(days(first_of(unit, today), today + timedelta(days=1), f'{unit} to date'), at, at + m.end(), relative=True)
        elif m := re.match(rf'(?:the\s+)?(last|previous|prior|preceding|this|current)\s+({UNIT})\b', rest):
            back = m[1] not in ('this', 'current')
            start = step(m[2], first_of(m[2], today), -back)
            item = Found(days(start, step(m[2], start, 1), f'{"last" if back else "this"} {m[2]}', *size_of(m[2])), at, at + m.end(), relative=True, back=(m[2], 1) if back else None)
        elif m := re.match(r'(?:the\s+)?week (?:of|starting|beginning)\s+(?:the\s+)?', rest):
            if (p := point(rest[m.end():], today, year)) and p[0].size == 1:
                start = first_of('week', date.fromisoformat(p[0].start))
                item = Found(days(start, start + timedelta(days=7), f'week of {start.isoformat()}'), at, at + m.end() + p[1], p[2])
        elif m := re.match(r'(between|from)\s+(?:the\s+)?', rest):
            first = point(rest[m.end():], today, year)
            if first and (n := re.match(r'\s+(?:and|to|through|thru|until|till|up to|-)\s+(?:the\s+)?', rest[m.end() + first[1]:])):
                middle = m.end() + first[1] + n.end()
                second = point(rest[middle:], today, year)
                if second:
                    if first[2] and not second[2] and second[0].start:
                        # "March 1 to March 15 2026": the year is said once.
                        first = point(rest[m.end():], today, int(second[0].start[:4]))
                    if second[2] and not first[2] and first[0].start:
                        second = point(rest[middle:], today, int(first[0].start[:4]))
                    a, b = first[0], second[0]
                    window = days(date.fromisoformat(a.start), date.fromisoformat(b.end), describe(a.start, b.end) if a.start < b.end else '')
                    if window.start[8:] == '01' and window.end[8:] == '01':
                        months = (int(window.end[:4]) - int(window.start[:4])) * 12 + int(window.end[5:7]) - int(window.start[5:7])
                        window = window.model_copy(update={'unit': 'month', 'size': months})
                    item = Found(window, at, at + middle + second[1], first[2] or second[2])
                    item.ends = (a, b)
        elif m := re.match(r'(since|after|before|until|till|through|up to|starting|on or after|on or before|as of)\s+(?:the\s+)?', rest):
            p = point(rest[m.end():], today, year)
            if p:
                window, word = p[0], m[1]
                start, end = date.fromisoformat(window.start), date.fromisoformat(window.end)
                name = window.label
                if word in ('since', 'starting', 'on or after'):
                    window = days(start, None, f'since {name}')
                elif word == 'after':
                    window = days(end, None, f'after {name}')
                elif word == 'before':
                    window = days(None, start, f'before {name}')
                else:
                    window = days(None, end, f'through {name}')
                item = Found(window, at, at + m.end() + p[1], p[2])
        if item is None and (p := point(rest, today, year)):
            named = re.match(rf'({MONTH})\b', rest)
            # "may" is a month only where a month can stand.
            if not (named and named[1] in ('may', 'march') and p[2] and not re.search(r'\b(?:in|during|for|of|vs|versus|and|to|with|about|use|by|last|this)\s+$', text[:at])):
                item = Found(p[0], at, at + p[1], p[2], relative=rest.startswith(('today', 'yesterday')))
        if item:
            found.append(item)
            at = item.end
        else:
            at += 1
            while at < len(text) and re.match(r'\w', text[at]):
                at += 1
    return found
