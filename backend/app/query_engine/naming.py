"""How database identifiers and stored values are read as ordinary words.

Pure text helpers: no database access, schema-specific vocabulary or metric inference.
"""
import re

# Conventional column abbreviations with one ordinary reading. Ambiguous ones
# (num, desc, cat, inv) are deliberately absent.
ABBREVIATIONS={'qty':'quantity','amt':'amount','cust':'customer','acct':'account','dept':'department',
    'txn':'transaction','addr':'address','emp':'employee','mgr':'manager','org':'organization'}
IRREGULAR={'people':'person','children':'child'}
# A stored value such as country "IN" must not be read out of the preposition "in".
FUNCTION_WORDS=set('a all am an and any are as at average be by count do for from go in is it many me my no not number of on or per so the to total we with'.split())


def split_name(name):
    """CustomerID -> Customer ID, SKUCode -> SKU Code. Lowercase prose is unchanged."""
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])',' ',name)


def words(name):
    return re.findall(r'[a-z0-9]+',split_name(name).casefold())


def singular(word):
    word=IRREGULAR.get(word) or (word[:-3]+'y' if word.endswith('ies') else word[:-1] if word.endswith('s') and not word.endswith(('ss','us','status')) else word)
    return ABBREVIATIONS.get(word,word)


def tokens(text):
    return {singular(w) for w in words(text)}


def phrase(name):
    return ' '.join(words(name))


def is_identifier(name):
    return words(name)[-1:] in (['id'],['key'])


def is_date_name(name,substrings=('date','timestamp')):
    return any(s in name.casefold() for s in substrings) or (len(words(name))>1 and words(name)[-1] in ('at','on'))


def value_spans(value,text,original=None):
    """Where a stored value is named, treating spaces, hyphens and underscores alike."""
    parts=[re.escape(p) for p in re.split(r'[\s_-]+',str(value).casefold()) if p]
    if not parts:
        return []
    pattern=r'(?<!\w)'+r'[\s_-]+'.join(parts)+r'(?!\w)'
    if str(value).casefold() in FUNCTION_WORDS:
        # "IN" counts only as written in the data; plain "in" is prose.
        if str(value)==str(value).casefold():
            return []
        return [m.span() for m in re.finditer(r'(?<!\w)'+re.escape(str(value))+r'(?!\w)',original or '')]
    if str(value)=='US' and not re.search(r'\bUS\b',original or ''):
        pattern=r'(?<!\bfor )'+pattern  # "Revenue for us" may mean our own; ask instead.
    return [m.span() for m in re.finditer(pattern,text)]


def named_values(catalog,table,column,text,original=None):
    """Sampled values named in the text. "paid search" is paid_search, not also paid."""
    found=[]
    for value in catalog.samples.get(table,{}).get(column,[]):
        bound=catalog.bindings.get(str(value).casefold())
        if bound and bound!=(table,column):
            continue
        spans=value_spans(value,text,original)
        if spans:
            found.append((value,spans))
    def inside(a,b):
        return b[0]<=a[0] and a[1]<=b[1] and a!=b
    return [v for v,spans in found if not all(any(inside(s,other) for w,others in found if w!=v for other in others) for s in spans)]
