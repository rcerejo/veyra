"""Rankings: "top 5 customers by revenue", "which country has the most users?".

A ranking is split into what is ranked, how it is measured, and the remaining
conditions. The last two are planned as an ordinary question, so every filter,
date and relationship passes the same coverage checks as anything else.
"""
import re

from app.query_engine.naming import is_identifier,phrase,singular,tokens,words
from app.schemas.query import CompositionalQuery,QueryFilter,QueryRanking

NUMBERS=dict(zip('one two three four five six seven eight nine ten'.split(),range(1,11)))
DEFAULT_LIMIT=10
LOW='bottom|lowest|fewest|least|smallest|lightest|worst'
HIGH='top|highest|most|largest|biggest|greatest|heaviest|best'
PERIODS={'day','week','month','year'}
# Fields whose values add up. Anything else (price, age, rating) needs total or average named.
ADDITIVE=set('revenue sale amount spend spending cost fee income profit quantity unit minute hour second cent usd eur gbp charge payment tax'.split())
_N=r'(?P<n>\d+|'+'|'.join(NUMBERS)+')'
_LEAD=r'(?:(?:please )?(?:show|list|give|find|get)(?: me)? |(?:what|which|who) (?:is|are|was|were) )?(?:(?:the|our|my) )?'
_BREAK=r'\b(?:in|from|during|where|whose|for|on|since|after|before|with|within|last|this|excluding|except|not)\b'
_FORMS=[
    # Top 5 customers by revenue / the 3 largest orders by amount / bottom ten ...
    _LEAD+rf'(?:{_N} )?(?P<d>{HIGH}|{LOW}) (?:{_N.replace("<n>","<n2>")} )?(?P<item>.+?) (?:by|ranked by|based on|in terms of) (?P<m>.+)',
    # Which 5 countries have the most users? What month had the highest revenue?
    rf'(?:which|what) (?:{_N} )?(?P<item>.+?) (?P<verb>has|have|had|made|makes?|placed|places?|generated|generates?|got|gets?|received|receives?|earned|earns?|brought in|brings?(?: in)?) (?:the )?(?P<d>most|highest|largest|greatest|biggest|fewest|lowest|least|smallest) (?P<m>.+)',
    # Customers with the most orders
    _LEAD+rf'(?:{_N} )?(?P<item>.+?) with (?:the )?(?P<d>most|highest|largest|greatest|biggest|fewest|lowest|least|smallest) (?P<m>.+)',
    # The 5 largest orders (only when there is one possible measure)
    _LEAD+rf'(?:{_N} )?(?P<d>{HIGH}|{LOW}) (?:{_N.replace("<n>","<n2>")} )?(?P<item>.+)',
]
MENTIONS=re.compile(rf'\b(?:{HIGH}|{LOW}|ranked)\b')


def is_ranking(text):
    # "At least/at most 5" are thresholds. "Best" alone names no measure.
    text=re.sub(r'\bat (?:least|most)\b','at',text)
    return bool(MENTIONS.search(text)) and not re.fullmatch(r'which .+ (?:is|are) best\W*',text)


def _parse(question):
    from app.query_engine.compositional import CoverageError
    body=re.sub(r'\s+',' ',question.strip()).rstrip('?.! ')
    ties=None
    found=re.search(r'[,.;?]?\s+(?:break|breaking) ties by (.+)$',body,re.I)
    if found:
        ties,body=found[1],body[:found.start()].rstrip('?.! ')
    for form in _FORMS:
        match=re.fullmatch(form,body,re.I)
        if match:
            parts=match.groupdict()
            break
    else:
        raise CoverageError('I could not tell what to rank and by which measure. Try "Top 5 <things> by <measure>".')
    numbers=[v for v in (parts.get('n'),parts.get('n2')) if v]
    if len(numbers)>1:
        raise CoverageError('Give one number of results to show.')
    limit=(NUMBERS.get(numbers[0].casefold()) or int(numbers[0])) if numbers else None
    if limit is not None and not 1<=limit<=5000:
        raise CoverageError('Ask for between 1 and 5000 results.')
    direction=parts['d'].casefold()
    item,measure=parts['item'].strip(),(parts.get('m') or '').strip()
    # Conditions can follow either part: "customers in Canada by revenue in March".
    conditions=[]
    for name,value in (('item',item),('measure',measure)):
        cut=re.search(_BREAK,value,re.I)
        if cut and cut.start()==0:
            raise CoverageError('I could not tell what to rank and by which measure. Try "Top 5 <things> by <measure>".')
        if cut:
            tail=value[cut.start():].strip()
            conditions.append(re.sub(r'^with\b','where',tail,flags=re.I))
            value=value[:cut.start()].strip()
        if name=='item':
            item=value
        else:
            measure=value
    if re.search(r'\b(?:and|or|then|versus|vs)\b|[,;&/]',item+' '+measure,re.I):
        raise CoverageError('Rank one kind of thing by one measure at a time; a second one will not be dropped.')
    if not item:
        raise CoverageError('Say what to rank, such as "Top 5 <things> by <measure>".')
    if limit is None:
        last=words(item)[-1:]
        single=(parts.get('verb') or '').casefold() in ('has','makes','places','generates','gets','receives','earns','brings','brings in') or bool(last) and singular(last[0])==last[0]
        limit=1 if single else DEFAULT_LIMIT
    return item,measure,conditions,direction in LOW.split('|'),direction,limit,ties


def partial_columns(noun,catalog):
    """The one descriptive column a shortened name can mean: "channel" for acquisition_channel."""
    wanted=tokens(noun.casefold())
    found=[(t.name,c.name) for t in catalog.tables.values() for c in t.columns
           if wanted and wanted<tokens(c.name) and not is_identifier(c.name) and not c.primary_key]
    return found if len(found)==1 else []


def _item_target(item,catalog):
    """Split "US customers" into a described thing and the words describing it."""
    from app.query_engine.compositional import CoverageError
    pieces=item.split()
    for start in range(len(pieces)):
        noun=' '.join(pieces[start:])
        wanted=tokens(noun.casefold())
        if wanted and (wanted<=PERIODS
                or any(tokens(t)==wanted for t in catalog.tables)
                or any(tokens(c.name)-{'id','key'}==wanted for t in catalog.tables.values() for c in t.columns)
                or any((tokens(c.name)-{'id','key'})<=wanted and tokens(t.name)<=wanted and wanted<=tokens(t.name)|tokens(c.name)
                       and tokens(c.name)-{'id','key'} for t in catalog.tables.values() for c in t.columns)):
            table=next((t for t in catalog.tables if tokens(t)==wanted),None)
            return noun,table,' '.join(pieces[:start])
    for start in range(len(pieces)):
        if partial_columns(' '.join(pieces[start:]),catalog):
            return ' '.join(pieces[start:]),None,' '.join(pieces[:start])
    raise CoverageError(f'I could not match "{item}" to a table or column to rank.')


def _measure(measure,item,catalog,own_table,direction):
    """Return a phrase naming the aggregate, or a column of the ranked row itself."""
    from app.query_engine.compositional import CoverageError,numeric_fields
    average=bool(re.search(r'\b(?:average|avg|mean)\b',measure,re.I))
    total=bool(re.search(r'\b(?:total|sum of|net|overall)\b',measure,re.I))
    counting=bool(re.search(r'\b(?:number of|count of|counts?)\b',measure,re.I))
    if re.search(r'\b(?:distinct|different|unique)\b',measure,re.I):
        counting=True
    if average+total+counting>1 and not (total and counting):
        raise CoverageError('Rank by one measure: a count, a total or an average.')
    bare=re.sub(r'\b(?:average|avg|mean|total|sum of|net|overall|number of|count of|counts?|the)\b',' ',measure,flags=re.I)
    bare=' '.join(bare.split())
    wanted=tokens(bare.casefold())
    if own_table and not (average or counting):
        numeric=numeric_fields(catalog,own_table)
        fields=[c.name for c in numeric if wanted and wanted<=tokens(c.name)|tokens(own_table) and wanted&tokens(c.name)]
        if not wanted:
            if direction in ('heaviest','lightest'):
                fields=[c.name for c in numeric if 'weight' in tokens(c.name)]
            elif direction in ('largest','biggest','smallest','highest','lowest'):
                fields=[c.name for c in numeric]
        if len(fields)==1:
            return None,fields[0]
        if len(fields)>1:
            raise CoverageError(f'Several fields could rank {own_table}: {", ".join(fields)}. Name one.',
                [f'Top 5 {phrase(own_table)} by {phrase(f)}' for f in fields[:3]])
    if not wanted:
        raise CoverageError(f'Say what to rank {item} by, such as a count or a total.')
    if counting:
        distinct='distinct ' if re.search(r'\b(?:distinct|different|unique)\b',bare,re.I) else ''
        return 'count '+distinct+re.sub(r'\b(?:distinct|different|unique)\b','',bare,flags=re.I).strip(),None
    columns=[(t,c.name) for t in catalog.tables for c in numeric_fields(catalog,t) if tokens(c.name)&wanted]
    if direction in ('most','fewest','least') and not (average or total) and any(tokens(t)==tokens(' '.join(bare.casefold().split()[-size:])) for t in catalog.tables for size in (1,2)) and not any(tokens(c)==wanted for _,c in columns):
        return 'count '+bare,None  # "Most cancelled orders" counts orders, even beside a column called order_total.
    if average or total:
        return ('average ' if average else 'total ')+bare,None
    # "Most users" counts a table. A table name that also names a number is not guessed.
    if any(tokens(t)<=wanted for t in catalog.tables) and not columns:
        return 'count '+bare,None
    if columns and (wanted&ADDITIVE or direction in ('most','fewest','least')):
        return 'total '+bare,None
    if columns:
        raise CoverageError(f'Should {bare} be totalled or averaged for each {item}?',
            [f'Top 5 {item} by total {bare}',f'Top 5 {item} by average {bare}'])
    return 'count '+bare,None


def _check_ties(ties,plan,ranked):
    """Accept an explicit tie rule only when it is the one that will be applied."""
    from app.query_engine.compositional import CoverageError
    if ties is None:
        return
    wanted=tokens(ties.casefold())
    down=bool(re.search(r'\bdesc(?:ending)?\b',ties,re.I))
    wanted-={'ascending','descending','asc','desc','the','then'}
    if not ranked or not wanted or not (wanted<=tokens(ranked.column)|tokens(ranked.table) and wanted&tokens(ranked.column)):
        raise CoverageError('That tie-break field is not part of this ranking. Leave it out, or use the identifier of what is ranked.')
    plan.ranking[-1].descending=down


def tie_note(composition,adapter,rows,columns):
    """Say so when the cut-off falls between equal values, or when time periods are absent."""
    from app.query_engine.compositional import compile_query
    notes=[]
    lead=composition.ranking[0]
    if composition.groupings and composition.groupings[0].grain:
        notes.append(f'A {composition.groupings[0].grain} with no matching records is not listed.')
    if len(rows)==composition.limit<5000:
        _,more,_=adapter.execute_readonly(compile_query(composition.model_copy(update={'limit':composition.limit+1})),composition.limit+1,8)
        name=lead.field.column if lead.field else columns[-1]
        if len(more)>len(rows) and more[-1][name]==more[-2][name]:
            notes.append('Others tie with the last result shown; ties are listed by identifier or name.')
    return ' '.join(notes)


def plan_ranking(question,catalog,plan_question):
    """plan_question plans the measure and conditions as an ordinary grouped question."""
    from app.query_engine.compositional import CoverageError,ref
    item,measure,conditions,ascending,direction,limit,ties=_parse(question)
    frequent=re.match(r'(?:common|frequent|popular)\s+(.+)',item,re.I)
    if frequent and direction=='most' and not measure:
        # "Most common event type" counts the rows that carry that column.
        item=frequent[1]
        noun,table,adjectives=_item_target(item,catalog)
        holders=[t.name for t in catalog.tables.values() for c in t.columns if tokens(c.name)==tokens(noun.casefold())]
        holders=holders or [t for t,_ in partial_columns(noun,catalog)]
        if table or len(holders)!=1:
            raise CoverageError(f'Say which records to count for each {noun}, such as "Top 5 {noun} by number of <records>".')
        measure='number of '+phrase(holders[0])
    noun,table,adjectives=_item_target(item,catalog)
    if adjectives:
        conditions.insert(0,f'for {adjectives} {noun}')
    grouping,row_field=_measure(measure,noun,catalog,table,direction)
    extra=(' '+' '.join(conditions)) if conditions else ''
    if row_field:
        inner=f'list {phrase(table)}{extra}'
    else:
        inner=f'{grouping}{extra} by {noun}'
    answer=plan_question(inner)
    if answer.sql is None:
        raise CoverageError(answer.clarification or 'This ranking could not be planned.',answer.suggestions)
    plan:CompositionalQuery=answer.plan.composition
    if row_field:
        if plan.entity!=table or plan.measure or plan.groupings:
            raise CoverageError(f'I could not list {phrase(table)} for this ranking.')
        value=ref(table,row_field)
        keys=[c.name for c in catalog.tables[table].columns if c.primary_key]
        plan.ranking=[QueryRanking(field=value,descending=not ascending)]+[QueryRanking(field=ref(table,k),descending=False) for k in keys]
        ranked=ref(table,keys[0]) if len(keys)==1 else None
        required=[value]
    else:
        if len(plan.groupings)!=1 or plan.measure is None:
            raise CoverageError('Rank one kind of thing by one measure at a time.')
        group=plan.groupings[0]
        # A group with no matching rows never appears, so the true lowest would be hidden.
        if ascending and plan.measure.function!='average' and not group.grain and (
                group.field.table!=plan.entity or plan.filters or plan.dates or is_identifier(group.field.column)):
            raise CoverageError(f'{noun.capitalize()} with no matching records would be missing from a lowest-first ranking, so the answer could be wrong. Ask for the highest, or for {noun} without related records.')
        plan.ranking=[QueryRanking(descending=not ascending),QueryRanking(field=group.field,descending=False)]
        ranked=None if group.grain else group.field
        required=[group.field]+([plan.measure.field] if plan.measure.function!='count' else [])
    _check_ties(ties,plan,ranked)
    # Blank names and missing amounts are not winners.
    for field in required:
        if not any(f.field==field and f.operator=='not_null' for f in plan.filters):
            plan.filters.append(QueryFilter(field=field,operator='not_null'))
    plan.limit=limit
    plan.requested_operations=[*dict.fromkeys([*plan.requested_operations,'ranking','limit'])]
    return answer.plan
