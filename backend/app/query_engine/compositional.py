"""Bounded compositional planning. Unsupported operations never become raw-table fallbacks."""
from datetime import date, timedelta
import math
import re

import sqlglot
from sqlglot import exp

from app.database.schema import SchemaCatalog
from app.query_engine.naming import is_date_name, is_identifier, named_values, phrase as spoken, singular, tokens, words
from app.query_engine.planner import MONTHS
from app.query_engine import clock
from app.query_engine.semantic import RELATIVE, SemanticResult, _time_window, _quote, _qualified
from app.schemas.query import (ColumnRef, CompositionalQuery, QueryDateConstraint, QueryFilter,
    QueryGrouping, QueryJoin, QueryMeasure, QueryPlan, QueryRanking)


class CoverageError(ValueError):
    def __init__(self,message,suggestions=()):
        super().__init__(message)
        self.suggestions=tuple(suggestions)


# Calendar buckets of stored ISO timestamps, in UTC. Weeks start on Monday.
GRAINS={'day':"DATE({0})",'week':"DATE({0}, 'weekday 0', '-6 days')",'month':"STRFTIME('%Y-%m', {0})",'year':"STRFTIME('%Y', {0})"}
YEAR=re.compile(r'\b(?:in|during)\s+20\d{2}\b(?!-)')
CALENDAR={'day':r'daily|each day|(?:per|by) (?:day|date)','week':'weekly|each week|(?:per|by) week',
    'month':'monthly|each month|(?:per|by) month','year':'yearly|annually|annual|each year|(?:per|by) year'}


def ref(table,column):
    return ColumnRef(table=table,column=column)


def numeric(column):
    return any(s in column.data_type.casefold() for s in ('int','real','float','double','numeric','decimal'))


def equality_value(column, raw):
    """Ground a scalar using declared type; never turn a numeric word into text SQL."""
    quoted=len(raw)>=2 and raw[0] in ('\"', "'") and raw[-1]==raw[0]
    value=raw[1:-1] if quoted else raw
    if not numeric(column):
        return value
    value=value.casefold()
    words=dict(zip(('zero','one','two','three','four','five','six','seven','eight','nine','ten'),range(11)))
    if not quoted and value in words:
        return words[value]
    if not re.fullmatch(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?',value):
        raise CoverageError(f'{column.name} is numeric. Specify a numeric value; quoted text and undefined numeric descriptions will not be substituted.')
    if re.fullmatch(r'[-+]?\d+',value):
        number=int(value)
        if not -(2**63)<=number<2**63:
            raise CoverageError('The numeric equality value exceeds SQLite integer range.')
        return number
    number=float(value)
    if not math.isfinite(number):
        raise CoverageError('The numeric equality value must be finite.')
    return number


def distinct_field(text,catalog,base):
    """Bind the requested distinct attribute/role, not an unconditional source PK."""
    target=re.search(r'\b(?:distinct|different|unique)\s+(.+?)(?=\s+(?:from|where|whose|with|by|during|in|on|for|have|has|belong)\b|[?!]|$)',text)
    if not target:
        raise CoverageError('Specify the field or entity identity to count distinctly.')
    raw=target[1].strip().rstrip('.')
    qualified=re.fullmatch(r'([a-z_]\w*)\.([a-z_]\w*)',raw)
    if qualified:
        actual={c.name.casefold():c.name for c in catalog.tables[base].columns}
        if qualified[1]!=base.casefold() or qualified[2] not in actual:
            raise CoverageError('The distinct field must resolve to the selected source table; specify the required relationship instead of substituting an ID.')
        return ref(base,actual[qualified[2]]),tokens(actual[qualified[2]])
    wanted=tokens(raw)-tokens('the a an number of are there records rows')
    table=catalog.tables[base]
    candidates=[]
    for column in table.columns:
        full=tokens(column.name)
        role=full-{'id','key'}
        if wanted==full or (role and wanted==role):
            candidates.append(column.name)
    # An entity name may identify a source FK, but only through a real declared edge.
    for key in table.foreign_keys:
        if key.target_table in catalog.tables and wanted==tokens(key.target_table):
            if key.target_column is None:
                raise CoverageError('The distinct entity relationship has an unresolved key.')
            same=[k for k in table.foreign_keys if k.constraint_id==key.constraint_id]
            if len(same)!=1:
                raise CoverageError('Composite distinct identities require an explicit supported definition.')
            candidates.append(key.column)
    candidates=list(dict.fromkeys(candidates))
    if len(candidates)==1:
        return ref(base,candidates[0]),wanted
    if len(candidates)>1:
        raise CoverageError('Multiple distinct identity fields or relationship roles match. Specify the source column, such as table.column.')
    primary=[c.name for c in table.columns if c.primary_key]
    if wanted==tokens(base) and len(primary)==1:
        return ref(base,primary[0]),wanted
    raise CoverageError('The requested distinct field or identity is unresolved. Specify its source column; I will not substitute the source row ID.')


def numeric_fields(catalog,table):
    fk={k.column for k in catalog.tables[table].foreign_keys}
    return [c for c in catalog.tables[table].columns if numeric(c) and not c.primary_key and c.name not in fk and not is_identifier(c.name)]


def date_field(catalog,table,question='',filters=()):
    """The date a question is about: the one it names, else the workspace default, else ask."""
    from app.query_engine.temporal import split_window
    columns=catalog.tables[table].columns
    fields=[c.name for c in columns if is_date_name(c.name)]
    default=catalog.date_defaults.get(table)
    if default and default not in fields:
        fields.append(default)
    if len(fields)==1:
        return ref(table,fields[0])
    if not fields:
        raise CoverageError(f'{table} has no column that is clearly a date. Choose its default date in Schema Explorer.')
    # Words that single out one date: "shipped" for shipped_at, but not "order" in order_date.
    shared=tokens(table)|set('date time timestamp datetime at on'.split())
    for column in columns:
        if column.name not in fields:
            shared|=tokens(column.name)
    own={f:tokens(f)-shared-set().union(*[tokens(o) for o in fields if o!=f]) for f in fields}
    text=question.casefold()
    asked=tokens(text)
    named=[f for f in fields if own[f]&asked]
    # "Paid orders in March" filters on a status; "orders paid in March" names the date.
    used=set()
    for f in filters:
        if f.value is not None:
            used|=tokens(str(f.value).casefold())
    before=re.split(r'\s+(?:by|per|each|daily|weekly|monthly|yearly)\b',split_window(text)[0])[0]
    adjacent=[f for f in named if own[f]&tokens(' '.join(words(before)[-2:]))]
    unexplained=[f for f in named if not own[f]&asked<=used]
    if len(adjacent)==1 and set(unexplained)<=set(adjacent):
        return ref(table,adjacent[0])
    if len(unexplained)==1 and not adjacent:
        return ref(table,unexplained[0])
    if not unexplained and not adjacent and default:
        return ref(table,default)
    suggestions=[]
    if not named and len(before)<len(question):
        suggestions=[f"{question[:len(before)]} {' '.join(w for w in words(f) if w in own[f])}{question[len(before):]}" for f in fields if own[f]]
    raise CoverageError(f'{table} has several dates: {", ".join(fields)}. Name one in the question, or choose a default date in Schema Explorer.',suggestions)


def literal(value):
    if isinstance(value,(int,float)):
        return str(value)
    return "'"+str(value).replace("'","''")+"'"


def field_sql(field):
    return _qualified(field.table,field.column)


def filter_sql(predicate):
    col=field_sql(predicate.field)
    if predicate.operator in ('is_null','not_null'):
        return col+(' IS NULL' if predicate.operator=='is_null' else ' IS NOT NULL')
    if predicate.operator in ('in','not_in'):
        listed=f"{col} IN ({', '.join(literal(v) for v in predicate.values)})"
        # Leaving out a value never leaves out rows where nothing was recorded.
        return listed if predicate.operator=='in' else f'({col} IS NULL OR NOT {listed})'
    operators={'eq':'=','ne':'<>','gt':'>','gte':'>=','lt':'<','lte':'<='}
    return f'{col} {operators[predicate.operator]} {literal(predicate.value)}'


def join_sql(join):
    if not join.equalities:
        raise CoverageError('Join predicate is missing.')
    return (' LEFT' if join.optional else '')+' JOIN '+_quote(join.right_table)+' ON '+' AND '.join(field_sql(a)+' = '+field_sql(b) for a,b in join.equalities)


def date_predicates(constraint):
    field=field_sql(constraint.field)
    if constraint.normalized:
        field=f'JULIANDAY({field})'
    result=[]
    for value,operator in ((constraint.start,'>=' if constraint.start_inclusive else '>'),
                           (constraint.end,'<=' if constraint.end_inclusive else '<')):
        if value:
            bound=literal(value)
            if constraint.normalized:
                bound=f'JULIANDAY({bound})'
            result.append(f'{field} {operator} {bound}')
    return result


def compile_query(plan):
    if plan.unresolved_operations:
        raise CoverageError('Resolve these requested operations: '+', '.join(plan.unresolved_operations))
    selected=[]
    for i,g in enumerate(plan.groupings):
        expression=field_sql(g.field)
        if g.grain:
            expression=GRAINS[g.grain].format(expression)
        selected.append(f'{expression} AS '+_quote('dimension' if i==0 else f'dimension_{i+1}'))
    if plan.measure:
        m=plan.measure
        arg=field_sql(m.field) if m.field else '*'
        if m.distinct:
            if m.field is None:
                raise CoverageError('Distinct counts require an explicit entity key.')
            arg='DISTINCT '+arg
        function={'count':'COUNT','sum':'SUM','average':'AVG','max':'MAX','min':'MIN'}[m.function]
        alias='record_count' if m.function=='count' else f'{m.function}_{m.field.column}'
        selected.append(f'{function}({arg}) AS {_quote(alias)}')
    elif not plan.groupings:
        selected=[_quote(plan.entity)+'.*']
    else:
        raise CoverageError('A grouping needs an explicit measure.')
    sql='SELECT '+('DISTINCT ' if plan.distinct else '')+', '.join(selected)+' FROM '+_quote(plan.entity)
    for join in plan.joins:
        sql+=join_sql(join)
    predicates=[filter_sql(f) for f in plan.filters]
    for related in plan.existence:
        if not related.correlations:
            raise CoverageError('Existence must remain correlated to the outer entity.')
        tables=[related.entity,*[j.right_table for j in related.joins]]
        if plan.entity in tables or len(tables)!=len(set(tables)):
            raise CoverageError('Self/repeated-table existence needs explicit aliases and is not supported.')
        if any(not ((a.table==plan.entity and b.table in tables) or (b.table==plan.entity and a.table in tables)) for a,b in related.correlations):
            raise CoverageError('Existence correlation must connect the outer entity to an inner table.')
        inner='SELECT 1 FROM '+_quote(related.entity)+''.join(join_sql(j) for j in related.joins)
        conditions=[field_sql(a)+' = '+field_sql(b) for a,b in related.correlations]
        conditions.extend(filter_sql(f) for f in related.filters)
        for constraint in related.dates:
            conditions.extend(date_predicates(constraint))
        for comparison in related.timestamps:
            if comparison.left.table not in tables or comparison.right.table!=plan.entity:
                raise CoverageError('Timestamp comparisons must bind an inner date role to the outer anchor.')
            op={'gt':'>','gte':'>=','lt':'<','lte':'<=','eq':'='}[comparison.operator]
            conditions.append(f'JULIANDAY({field_sql(comparison.left)}) {op} JULIANDAY({field_sql(comparison.right)})')
            predicates.append(f'JULIANDAY({field_sql(comparison.right)}) IS NOT NULL')
        if len(related.correlations)==1 and not related.timestamps:
            # One set of keys, worked out once. A lookup per row would time out on large tables without an index.
            a,b=related.correlations[0]
            key,owner=(b,a) if a.table==plan.entity else (a,b)
            found=inner.replace('SELECT 1',f'SELECT {field_sql(key)}',1)
            if conditions[1:]:
                found+=' WHERE '+' AND '.join(conditions[1:])
            absent=related.negated
            if related.count_operator:
                op={'gt':'>','gte':'>=','lt':'<','lte':'<=','eq':'='}[related.count_operator]
                n=int(related.count_value)
                # A row with nothing related counts as 0, and it is not among the keys.
                absent={'>':0>n,'>=':0>=n,'<':0<n,'<=':0<=n,'=':n==0}[op]
                found+=f" GROUP BY {field_sql(key)} HAVING {'NOT ' if absent else ''}COUNT(*) {op} {n}"
            member=f'{field_sql(owner)} IN ({found})'
            predicates.append(f'NOT COALESCE({member}, 0)' if absent else member)
            continue
        if related.count_operator:
            op={'gt':'>','gte':'>=','lt':'<','lte':'<=','eq':'='}[related.count_operator]
            predicates.append('('+inner.replace('SELECT 1','SELECT COUNT(*)',1)+' WHERE '+' AND '.join(conditions)+f') {op} {int(related.count_value)}')
            continue
        predicates.append(('NOT ' if related.negated else '')+'EXISTS ('+inner+' WHERE '+' AND '.join(conditions)+')')
    for d in plan.dates:
        predicates.extend(date_predicates(d))
    if predicates:
        sql+=' WHERE '+' AND '.join(predicates)
    if plan.groupings:
        sql+=' GROUP BY '+', '.join(str(i+1) for i in range(len(plan.groupings)))
    if plan.ranking:
        # A ranked grouping is addressed by position, so a calendar bucket orders as displayed.
        positions={(g.field.table,g.field.column):str(i+1) for i,g in enumerate(plan.groupings)}
        def target(field):
            return str(len(selected)) if field is None else positions.get((field.table,field.column)) or field_sql(field)
        sql+=' ORDER BY '+', '.join(target(r.field)+(' DESC' if r.descending else ' ASC') for r in plan.ranking)
    elif plan.groupings and plan.groupings[0].grain:
        sql+=' ORDER BY '+', '.join(str(i+1) for i in range(len(plan.groupings)))  # Time reads in order.
    elif plan.groupings:
        sql+=' ORDER BY '+str(len(selected))+' DESC'
    elif not plan.measure:
        sql+=' ORDER BY 1'
    if plan.groupings or not plan.measure or plan.ranking:
        sql+=f' LIMIT {plan.limit}'
    return sql


def validate_coverage(plan,sql):
    """Conservative AST contract, including predicate Boolean structure and literal values.

    Not a SQL semantic-equivalence prover. Model rewrites with a different structure
    are withheld rather than assuming equivalent coverage.
    """
    expected=sqlglot.parse_one(compile_query(plan),read='sqlite')
    actual=sqlglot.parse_one(sql,read='sqlite')
    for node in (expected,actual):
        for identifier in node.find_all(exp.Identifier):
            identifier.set('quoted',False)
    for key,label in [('where','filters/date constraints'),('group','groupings'),('joins','relationships'),
                      ('expressions','measure/projection/distinctness'),('distinct','distinctness'),
                      ('from_','entity'),('order','ranking'),('limit','limit')]:
        if expected.args.get(key)!=actual.args.get(key):
            raise CoverageError(f'Generated SQL does not preserve the structured {label}.')
    if expected!=actual:
        raise CoverageError('Generated SQL adds an unplanned clause or changes the structured query.')


def joins_to(catalog,base,targets,question):
    joined={base}
    output=[]
    for target in targets:
        if target in joined:
            continue
        from app.query_engine.relationships import _paths
        if len(_paths(catalog,base,target))>1:
            raise CoverageError(f'{base} reaches {target} through more than one table. Specify which relationship to use.')
        path=catalog.join_path(base,target)
        if not path:
            raise CoverageError(f'No explicit relationship connects {base} to {target}.')
        for left,right in zip(path,path[1:]):
            if right in joined:
                continue
            edges=[]
            for child,parent in ((left,right),(right,left)):
                groups={}
                for k in catalog.tables[child].foreign_keys:
                    if k.target_table==parent:
                        groups.setdefault(k.constraint_id,[]).append(k)
                for identity,keys in groups.items():
                    if any(k.target_column is None for k in keys):
                        raise CoverageError(f'The relationship from {child} to {parent} has an unresolved referenced key.')
                    if child==right:
                        raise CoverageError('This relationship expands the fact grain. Explicit preaggregation or a distinct entity definition is required before joining.')
                    score=len(tokens(' '.join(k.column for k in keys)) & tokens(question))
                    edges.append((score,identity,[(ref(child,k.column),ref(parent,k.target_column)) for k in sorted(keys,key=lambda k:k.sequence)]))
            if not edges:
                raise CoverageError(f'No validated relationship connects {left} to {right}.')
            edges.sort(key=lambda e:-e[0])
            if len(edges)>1 and edges[0][0]==edges[1][0]:
                raise CoverageError(f'{left} has multiple relationships to {right}. Specify the relationship role, such as origin or destination.')
            _,identity,equalities=edges[0]
            output.append(QueryJoin(left_table=left,right_table=right,equalities=equalities,constraint_id=identity))
            joined.add(right)
    return output


NEGATION=re.compile(r"\b(?:(?:is|are|was|were|that|which|who)\s+)*(?:not|excluding|except(?:\s+for)?|other\s+than)\s+(?:(?:from|in|on|the|a|for|with)\s+)*(.+?)(?=\s+(?:by|per|in|on|during|from|since|before|after|with|where|last|this|for)\b|[?!.]|$)")


def split_negation(question):
    """Take out one "not from US" / "excluding refunded" part, to be grounded on its own."""
    found=list(NEGATION.finditer(question.casefold()))
    if len(found)>1:
        raise CoverageError('Leave out one thing at a time; a second exclusion will not be dropped.')
    if not found:
        return question,None
    match=found[0]
    return question[:match.start()]+' '*(match.end()-match.start())+question[match.end():],question[match.start(1):match.end(1)]


def parent_tables(catalog,base):
    parents=[]
    frontier=[base]
    for _ in range(3):
        frontier=sorted({k.target_table for t in frontier for k in catalog.tables[t].foreign_keys
                         if k.target_table in catalog.tables}-{base,*parents})
        parents+=frontier
    return parents


def excluded_filter(catalog,base,fragment):
    """Ground what is left out. Every word has to be a stored value of one column."""
    low=fragment.casefold()
    for tables in ([base],parent_tables(catalog,base)):
        places=[(t,c,v) for t in tables for c in catalog.samples.get(t,{}) if (v:=named_values(catalog,t,c,low,fragment))]
        if len(places)>1:
            raise CoverageError(f'"{fragment.strip()}" could refer to '+' or '.join(f'{t}.{c}' for t,c,_ in places)+'. Name the field you mean.')
        if places:
            table,column,values=places[0]
            known=tokens(' '.join(str(v).casefold() for v in values))|tokens(table)|tokens(base)|tokens(column)|tokens('or and the a any one ones record row')
            if left:=tokens(low)-known:
                raise CoverageError(f'I could not tell what to leave out: {", ".join(sorted(left))} does not match a stored value.')
            return QueryFilter(field=ref(table,column),operator='not_in',values=values)
    raise CoverageError(f'I could not tell what to leave out: "{fragment.strip()}" does not match a stored value.')


def listed_values(catalog,table,column,values,text,question):
    """True when several values of one column are given as a list, such as "US or CA"."""
    from app.query_engine.naming import value_spans
    spans=sorted(s for v in values for s in value_spans(v,text,question))
    return len(spans)==len(values) and all(re.fullmatch(r'\s*(?:,\s*)?(?:(?:or|and)\s+)?(?:(?:from|in|the)\s+)*',text[a[1]:b[0]]) and text[a[1]:b[0]].strip() for a,b in zip(spans,spans[1:]))


def value_filter(catalog,table,column,values,text,question):
    if len(values)==1:
        return QueryFilter(field=ref(table,column),operator='eq',value=values[0])
    if not listed_values(catalog,table,column,values,text,question):
        raise CoverageError('Multiple category values require an explicit AND/OR choice.')
    return QueryFilter(field=ref(table,column),operator='in',values=values)


def parent_filters(catalog,base,subject,question,existing):
    """Ground category values stored on a parent, as in "orders from US customers".

    Only child-to-parent keys are followed, so the filter cannot multiply or drop
    base rows. A value found in several places is asked about, never picked.
    """
    parents=parent_tables(catalog,base)
    spoken_for=tokens(base)|tokens(' '.join(str(v).casefold() for f in existing for v in [f.value,*f.values]))
    for column in catalog.tables[base].columns:
        spoken_for|=tokens(column.name)
    found={}
    for table in parents:
        for column in catalog.samples.get(table,{}):
            matched=[v for v in named_values(catalog,table,column,subject,question)
                     if not tokens(str(v).casefold())<=spoken_for|tokens(table)]
            if matched:
                found.setdefault(tuple(sorted(str(v).casefold() for v in matched)),[]).append((table,column,matched))
    filters=[]
    for places in found.values():
        if len(places)>1:
            mentioned=tokens(subject)
            scores=[2*(tokens(c)<=mentioned)+(tokens(t)<=mentioned) for t,c,_ in places]
            places=[p for p,score in zip(places,scores) if score==max(scores)]
        if len(places)>1:
            options=' or '.join(f'{t}.{c}' for t,c,_ in places)
            raise CoverageError(f'"{' or '.join(map(str,places[0][2]))}" could refer to {options}. Name the field you mean.')
        table,column,values=places[0]
        filters.append(value_filter(catalog,table,column,values,subject,question))
    return filters


def _date_request(text):
    return re.search(r'\b('+'|'.join(MONTHS)+r')\b|\b20\d{2}-\d{2}-\d{2}\b|'+RELATIVE,text) or YEAR.search(text)


def parse_dates(text,catalog,base,question='',filters=()):
    # Multiple linked timestamp roles must not be reduced to one month predicate.
    if re.search(r'\bbut\b|\bthen\b',text):
        raise CoverageError('This query needs multiple related date roles; specify or configure their relationship before analysis.')
    field=date_field(catalog,base,question or text,filters)
    years=re.findall(r'\b(20\d{2})\b',text)
    year=int(years[-1]) if years else clock.today().year
    pattern=r'\b('+'|'.join(MONTHS)+r')\s+(\d{1,2})(?!\d)\b'
    named=list(re.finditer(pattern,text))
    if named:
        days=[date(year,MONTHS[m[1]],int(m[2])) for m in named]
        if len(days)>2:
            raise CoverageError('More than two date boundaries need an explicit window definition.')
        before=text[:named[0].start()]
        start=None if re.search(r'\bbefore\s*$',before) else days[0].isoformat()
        if re.search(r'\bafter\s*$',before) and not re.search(r'\b(?:on|at) or after\s*$',before):
            start=(days[0]+timedelta(days=1)).isoformat()
        end=days[-1].isoformat() if len(days)==2 or start is None else None
        if len(days)==2 and re.search(r'\b(through|inclusive)\b',text):
            end=(days[-1]+timedelta(days=1)).isoformat()
        if len(days)==1 and start and not re.search(r'\b(?:after|since|from|starting)\s*(?:on\s*)?$',before):
            end=(days[0]+timedelta(days=1)).isoformat()
        return QueryDateConstraint(field=field,start=start,end=end)
    iso=re.findall(r'\b20\d{2}-\d{2}-\d{2}\b',text)
    if iso:
        days=[date.fromisoformat(v) for v in iso]
        if len(days)!=2:
            raise CoverageError('Specify both ISO date boundaries and whether the end is exclusive.')
        if re.search(r'\b(through|inclusive)\b',text):
            days[1]+=timedelta(days=1)
        return QueryDateConstraint(field=field,start=days[0].isoformat(),end=days[1].isoformat())
    if len(re.findall(r'\b(?:'+'|'.join(MONTHS)+r')\b',text))>1:
        raise CoverageError('Name one month, or give both dates of the window; a second month will not be dropped.')
    if YEAR.search(text) and not re.search(r'\b(?:'+'|'.join(MONTHS)+r')\b',text) and len(set(years))==1:
        return _bounded(text,field,f'{year}-01-01',f'{year+1}-01-01')
    window=_time_window(text)
    if window:
        return _bounded(text,field,window[0],window[1])
    raise CoverageError('The requested date condition is not supported; specify a clear calendar window.')


def _bounded(text,field,start,end):
    """"Before March 2025" ends where March starts; "after 2024" starts where 2024 ends."""
    word=re.search(r'\b(on or after|on or before|before|after|since|starting|until|till|through|up to)\s+(?:the\s+)?(?:'+'|'.join(MONTHS)+r'|20\d{2}|q[1-4]|last|this|yesterday|today)\b',text)
    word=word[1] if word else None
    if word=='before':
        start,end=None,start
    elif word=='after':
        start,end=end,None
    elif word in ('since','starting','on or after'):
        end=None
    elif word:
        start=None
    return QueryDateConstraint(field=field,start=start,end=end)


def plan_compositional(question,catalog,today=None):
    question=question.strip()
    if not re.search(r'\bUS\b',question):
        question=re.sub(r'\b(show|give|tell|get)(\s+)us\b',r'\1\2me',question,flags=re.I)
    text=question.casefold()
    plan=None
    try:
        from app.query_engine.ranking import ADDITIVE,is_ranking,partial_columns,plan_ranking
        if is_ranking(text):
            ranked=plan_ranking(question,catalog,lambda inner:plan_compositional(inner,catalog,today=today))
            sql=compile_query(ranked.composition)
            validate_coverage(ranked.composition,sql)
            return SemanticResult(plan=ranked,sql=sql)
        from app.query_engine.activity_planner import plan_activity
        activity=plan_activity(text,catalog,today=today,original=question)
        if activity is not None:
            sql=compile_query(activity)
            validate_coverage(activity,sql)
            return SemanticResult(plan=QueryPlan(intent='aggregation',metric='distinct_observed_entities',
                dimensions=[g.field.column for g in activity.groupings],relevant_tables=[activity.entity,*[j.right_table for j in activity.joins]],composition=activity),sql=sql)
        from app.query_engine.relationships import plan_relationship
        plan=plan_relationship(text,catalog,today=today,original=question)
        if plan is not None:
            sql=compile_query(plan)
            validate_coverage(plan,sql)
            relevant=[plan.entity]
            for related in plan.existence:
                relevant.extend([related.entity,*[j.right_table for j in related.joins]])
            return SemanticResult(plan=QueryPlan(intent='aggregation' if plan.measure else 'lookup',
                metric=plan.measure.function if plan.measure else None,relevant_tables=list(dict.fromkeys(relevant)),composition=plan),sql=sql)
        if re.search(r'\b(retention|churn|activation|conversion|funnel|best)\b|\b(?:daily|weekly|monthly) active users\b',text):
            raise CoverageError('Confirm the metric definition, entity, qualifying activity and observation window before calculating this analytical metric.')
        if re.search(r'\b(then|fraction|ratio|without|having)\b|\bwith no\b|\bwho are not\b|\bmore than (?:one|two)\b|\bat least (?:two|three)\b',text):
            raise CoverageError('This request needs an ordered, ratio, or related-record condition that this planner version cannot compile safely. Specify the relationship/steps and denominator; it will not be replaced by a simple count.')
        question,left_out=split_negation(question)
        text=question.casefold()
        assumed=[]
        grouping_match=re.search(r'\b(?:by|per|in each)\s+(.+?)(?:\s+(?:in|from|during|where|for)\b|$)',text)
        if len(re.findall(r'\b(?:by|per|in each)\s+(?!(?:day|date|week|month|year)s?\b(?!\s+(?:and|,)))',text))>1:
            raise CoverageError('Two groupings or denominators were requested (for example "per user by country"). Ask for one, or list the groupings together as "by A and B".')
        grouping_text=(re.split(r',?\s+(?:including|counting|deduplicating|not|breaking|allowing)\b',grouping_match[1],maxsplit=1)[0] if grouping_match else '')
        subject=text[:grouping_match.start()] if grouping_match else text
        # Conditions may follow the grouping ("by country for mobile users"). Blanking the
        # grouping itself keeps every offset aligned with the original question.
        conditions=text[:grouping_match.start()]+' '*(grouping_match.end(1)-grouping_match.start())+text[grouping_match.end(1):] if grouping_match else text
        qt=tokens(subject)
        scores={t:len(tokens(t)&qt)*10+(25 if spoken(t) in subject else 0) for t in catalog.tables}
        average=bool(re.search(r'\b(average|avg|mean)\b',text))
        # "Average revenue per order" is one average over orders, not one row for each order.
        if average and grouping_match and grouping_match[0].startswith('per ') and tokens(grouping_text) in [tokens(t) for t in catalog.tables]:
            unit=next(t for t in catalog.tables if tokens(t)==tokens(grouping_text))
            if any((tokens(c.name)-{'id','key'})&tokens(subject) for c in numeric_fields(catalog,unit)):
                assumed.append((f'per {grouping_text.strip()}',f'one average over all {spoken(unit)}'))
                text=text[:grouping_match.start()]+' of '+text[grouping_match.start()+4:]
                question=question[:grouping_match.start()]+' of '+question[grouping_match.start()+4:]
                subject=conditions=text
                grouping_match=None
                grouping_text=''
                qt=tokens(subject)
                scores={t:len(tokens(t)&qt)*10+(25 if spoken(t) in subject else 0) for t in catalog.tables}
        summing=bool(re.search(r'\b(total|sum|net|how much)\b',text))
        counting=bool(re.search(r'\b(how many|counts?|number of)\b',text))
        if average and (counting or re.search(r'\b(total|sum|how much)\b',text)):
            raise CoverageError('An average combined with a count or total needs a definition: say the average of which field, or ask for one measure.')
        metric_candidates=[]
        for table in catalog.tables:
            for c in numeric_fields(catalog,table):
                overlap=len((tokens(c.name)-{'id','key'})&tokens(subject))
                if overlap:
                    metric_candidates.append((overlap+scores[table]/100,table,c.name))
        # A second measure must not vanish behind the first.
        if re.search(r'\band\b|,|&|\bvs\b|\bversus\b',subject):
            named=[m for m in re.split(r'\band\b|,|&|\bvs\b|\bversus\b',subject)
                   if re.search(r'\b(?:average|avg|mean|total|sum|net|how much|how many|counts?|number of)\b',m)
                   or (average or summing or counting) and any((tokens(c.name)-{'id','key'})&tokens(m) for t in catalog.tables for c in numeric_fields(catalog,t))
                   or (average or summing) and any(tokens(t)==tokens(m) for t in catalog.tables)]
            if len(named)>1 and not re.search(r'\b(?:at least|at most|over|under|than|between|after|before|from)\b',subject):
                raise CoverageError('Two measures were requested. Ask for one at a time; the second will not be dropped.')
        periodic=any(re.search(rf'\b(?:{pattern})\b',text) for pattern in CALENDAR.values())
        if not (average or summing or counting) and (periodic or grouping_match):
            # "Weekly revenue" is a total; "weekly orders" is a count of orders.
            if any(tokens(c)&tokens(subject)&ADDITIVE for _,_,c in metric_candidates):
                summing=True
            elif periodic and not metric_candidates:
                counting=True
            elif not metric_candidates and any(tokens(t)<=qt for t in catalog.tables):
                counting=True
                assumed.append((' '.join(subject.split()),'the number of them'))
        if not (average or summing or counting) and not grouping_match and not re.search(r'\band\b|,|&|\b(?:list|rows?|records?|details?|each)\b',subject):
            # "Revenue in March" asks for the total. "Orders with revenue over 50" asks for orders.
            table_words=set().union(*[tokens(t) for t in catalog.tables])
            spoken_words=[singular(w) for w in words(re.split(r'\b(?:from|for|in|on|during|with|where|of|last|this|since|before|after|today|yesterday|q[1-4])\b',text,maxsplit=1)[0])]
            additive=[w for w in spoken_words if w in ADDITIVE and any(w in tokens(c) for _,_,c in metric_candidates)]
            if additive and not re.search(r'\b(?:which|who)\b',text) and (spoken_words[-1]==additive[-1]) and not any(w in table_words-set(additive) and spoken_words[-2:]!=[w,additive[-1]] for w in spoken_words):
                summing=True
                assumed.append((additive[-1],f'the total {additive[-1]}'))
        if (average or summing) and metric_candidates:
            metric_candidates.sort(reverse=True)
            if len(metric_candidates)>1 and metric_candidates[0][0]==metric_candidates[1][0]:
                raise CoverageError('Multiple numeric measures match. Specify the table and measure column.')
            _,base,measure_column=metric_candidates[0]
        else:
            ranked=sorted(scores,key=lambda t:(-scores[t],t))
            if not ranked or scores[ranked[0]]==0:
                raise CoverageError('I could not identify the fact/entity table. Use its name, or teach Veyra which table your word means.')
            # "Count gifts for gold customers" counts gifts: the noun after the verb leads.
            # If the other table goes unused, the related-table check below still refuses.
            head=re.match(r'(?:how many|count|number of|list|show)\s+(?:all\s+|the\s+)*(.+)',text)
            lead=[t for t in ranked if scores[t]==scores[ranked[0]] and head and tokens(' '.join(words(head[1])[:len(words(t))]))==tokens(t)]
            if len(lead)==1:
                ranked=lead
            if len(ranked)>1 and scores[ranked[0]]==scores[ranked[1]]:
                raise CoverageError('I found multiple equally likely tables: '+', '.join(t for t in ranked if scores[t]==scores[ranked[0]])+'. Specify the entity or relationship.')
            base=ranked[0]
            measure_column=None
        noun=words(base)[-1]
        if measure_column and summing and not (counting or average) and singular(noun)!=noun and re.search(rf'\btotal (?:number of )?{re.escape(noun)}\b',text) and singular(noun) in tokens(measure_column) and not (tokens(measure_column)-tokens(base))&qt:
            # "Total bills" beside a bill_amount column: how many, or how much?
            raise CoverageError(f'"Total {noun}" could be how many {noun} there are, or their {spoken(measure_column)} added up. Say which.',
                [re.sub(r'\btotal\b','how many',text,count=1),re.sub(rf'\btotal {re.escape(noun)}\b',f'total {spoken(measure_column)}',text,count=1)])
        plan=CompositionalQuery(entity=base)
        if counting:
            plan.measure=QueryMeasure(function='count')
        elif average or summing:
            if not measure_column and summing and not average and re.search(r'\btotal\b',text) and tokens(base)<=qt:
                counting=True  # "Total orders" has nothing to add up, so it counts them.
                assumed.append((f'total {spoken(base)}',f'the number of {spoken(base)}'))
                plan.measure=QueryMeasure(function='count')
            elif not measure_column:
                raise CoverageError(f'Which numeric field from {base} should I aggregate?')
            else:
                plan.measure=QueryMeasure(function='average' if average else 'sum',field=ref(base,measure_column))
        if plan.measure:
            plan.requested_operations.append('measure')
        periods=[]
        # Group dimensions are individually grounded, not collapsed to one lexical match.
        if grouping_match:
            for phrase in re.split(r'\s+and\s+|,',grouping_text):
                if (period:=phrase.strip().removesuffix('s')) in GRAINS or period=='date' and not any(c.name.casefold()=='date' for c in catalog.tables[base].columns):
                    periods.append('day' if period=='date' else period)
                    continue
                candidates=[]
                pt=tokens(phrase)
                for table in catalog.tables.values():
                    for c in table.columns:
                        ct=tokens(c.name)-{'id','key'}
                        if ct and ct<=pt:
                            identifier=c.primary_key or is_identifier(c.name)
                            score=len(ct)*10+len(tokens(table.name)&pt)*3+(1 if table.name==base else 0)+(0 if identifier else 5)
                            candidates.append((score,table.name,c.name))
                if not candidates:
                    # "By customer" where the customer table's key is just "id".
                    for table in catalog.tables.values():
                        keys=[c.name for c in table.columns if c.primary_key]
                        if tokens(table.name)==pt and len(keys)==1:
                            candidates.append((0,table.name,keys[0]))
                if not candidates:
                    candidates=[(0,t,c) for t,c in partial_columns(phrase,catalog)]
                candidates.sort(reverse=True)
                if not candidates or (len(candidates)>1 and candidates[0][0]==candidates[1][0]):
                    raise CoverageError(f'The grouping "{phrase}" is missing or ambiguous; specify table.column and its relationship role.')
                _,table,col=candidates[0]
                plan.groupings.append(QueryGrouping(field=ref(table,col)))
            plan.requested_operations.append('grouping')
            if plan.measure is None:
                # A grouping-only phrase must not silently invent a measure.
                if re.search(r'\b(break down|breakdown)\b',text):
                    plan.measure=QueryMeasure(function='count')
                else:
                    raise CoverageError('Specify whether to count rows or aggregate a numeric field for this grouping.')
        for grain,pattern in CALENDAR.items():
            if re.search(rf'\b(?:{pattern})\b',text):
                periods.append(grain)
        periods=list(dict.fromkeys(periods))
        if len(periods)>1:
            raise CoverageError('Choose one calendar period: day, week, month or year.')
        if periods:
            if plan.measure is None:
                raise CoverageError('Say what to measure for each period, such as a count or a total.')
        # Distinct entities require a key, not COUNT(*).
        distinct_words=set()
        if re.search(r'\b(distinct|different|unique)\b',text):
            if not counting:
                raise CoverageError('Specify the distinct key and whether to count or list unique entities.')
            identity,distinct_words=distinct_field(text,catalog,base)
            plan.measure=QueryMeasure(function='count',field=identity,distinct=True)
            plan.requested_operations.append('distinct')
            # Related participation cannot be silently replaced by all entities.
            if re.search(r'\b(have|has|belong|with)\b',subject):
                raise CoverageError('A distinct participating-entity count needs the related fact table and participation condition; configure that relationship explicitly.')
        # Equality filters are based on bounded safe category samples.
        explicit_equalities=[]
        sample_subject=conditions
        # Terminal prose punctuation is not part of an unquoted value. Quoted
        # literals (including their punctuation) remain untouched.
        equality_question=question.rstrip().rstrip('.?!')
        for column in catalog.tables[base].columns:
            phrase=r'[ _]*'.join(re.escape(p) for p in words(column.name))
            value_pattern=r'(\"[^\"]*\"|\'[^\']*\'|[^\s,;?!]+)'
            matches=list(re.finditer(r'\b'+phrase+r'\s+(?:is|equals|=)\s+'+value_pattern,equality_question,re.I))
            # A bounded numeric adjective form: "with zero fee". Do not
            # infer an operator for arbitrary field/value proximity.
            if numeric(column):
                number_pattern=r'(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)'
                # "minutes of lesson viewing" is a measure description, not
                # an equality. Only a bounded numeric literal licenses "of".
                matches+=list(re.finditer(r'\b'+phrase+r'\s+of\s+('+number_pattern+r')(?=$|[\s,;?!])',equality_question,re.I))
                matches+=list(re.finditer(r'\bwith\s+(zero|one|two|three|four|five|six|seven|eight|nine|ten)\s+'+phrase+r'\b',equality_question,re.I))
            if len(matches)>1:
                raise CoverageError('Multiple explicit equalities for one field need a supported Boolean definition; no condition will be dropped.')
            match=matches[0] if matches else None
            if match and match[1].casefold() not in ('missing','null','not'):
                explicit_equalities.append((column,match[1]))
                # A value bound to one explicit field is not a category predicate
                # on every other column which happens to contain the same value.
                sample_subject=sample_subject[:match.start()]+' '*(match.end()-match.start())+sample_subject[match.end():]
        for column in catalog.samples.get(base,{}):
            matched=named_values(catalog,base,column,sample_subject,question)
            if matched:
                plan.filters.append(value_filter(catalog,base,column,matched,sample_subject,question))
        plan.filters.extend(parent_filters(catalog,base,sample_subject,question,plan.filters))
        # Explicit column equality supports values not present in samples.
        equality_words=set()
        has_numeric_equality=False
        identified=set()
        for column,raw in explicit_equalities:
            value=equality_value(column,raw)
            plan.filters=[f for f in plan.filters if f.field!=ref(base,column.name)]
            plan.filters.append(QueryFilter(field=ref(base,column.name),operator='eq',value=value))
            equality_words|=tokens(raw.casefold())
            has_numeric_equality|=numeric(column)
        # "User 5" names one row by its identifier.
        for table in catalog.tables.values():
            name=words(table.name)
            single=r'[ _]'.join([*map(re.escape,name[:-1]),re.escape(singular(name[-1]))])
            found=re.findall(rf'\b{single}\s+(?:id\s+|number\s+|#)?(\d+)\b',text)
            keys=[c.name for c in table.columns if c.primary_key and numeric(c)]
            if not found or len(keys)!=1:
                continue
            links=[k.column for k in catalog.tables[base].foreign_keys if k.target_table==table.name]
            if table.name!=base and len(links)!=1:
                continue
            if len(set(found))>1:
                raise CoverageError(f'Name one {name[-1]} at a time.')
            column=keys[0] if table.name==base else links[0]
            if not any(f.field==ref(base,column) for f in plan.filters):
                plan.filters.append(QueryFilter(field=ref(base,column),operator='eq',value=int(found[0])))
            equality_words|=tokens(table.name)
            has_numeric_equality=True
            identified.add(table.name)
        numeric_columns=numeric_fields(catalog,base)
        mentioned=[c for c in numeric_columns if (tokens(c.name)-{'id','key'})&tokens(subject)]
        candidate=mentioned[0] if len(mentioned)==1 else numeric_columns[0] if len(numeric_columns)==1 else None
        comparators=list(re.finditer(r'\b(at least|at most|greater than|less than|more than|heavier than|over|under)\s+(-?\d+(?:\.\d+)?)',text))
        for comparator in comparators:
            if not candidate:
                raise CoverageError('Specify which numeric field the requested threshold applies to.')
            operator={'at least':'gte','at most':'lte','greater than':'gt','more than':'gt','heavier than':'gt','over':'gt','under':'lt','less than':'lt'}[comparator[1]]
            plan.filters.append(QueryFilter(field=ref(base,candidate.name),operator=operator,value=float(comparator[2])))
        between=re.search(r'\bbetween\s+(-?\d+(?:\.\d+)?)\s+and\s+(-?\d+(?:\.\d+)?)\b(?!-)',text)
        if between:
            if not candidate:
                raise CoverageError('Specify which numeric field the requested range applies to.')
            for operator,value in (('gte',between[1]),('lte',between[2])):
                plan.filters.append(QueryFilter(field=ref(base,candidate.name),operator=operator,value=float(value)))
            comparators.append(between)
            assumed.append((between[0],f'{base}.{candidate.name}, both ends included'))
        if re.search(r'\bnegative\b',text):
            if not candidate:
                raise CoverageError('Specify the numeric field whose values must be negative.')
            plan.filters.append(QueryFilter(field=ref(base,candidate.name),operator='lt',value=0))
        if re.search(r'\b(missing|null|nonmissing)\b',text):
            fields=[c for c in catalog.tables[base].columns if not c.primary_key and not is_identifier(c.name) and (tokens(c.name)-{'id','key'}-tokens(base) or tokens(c.name))&tokens(subject)]
            if len(fields)!=1:
                raise CoverageError('Specify which field is missing or nonmissing.')
            plan.filters.append(QueryFilter(field=ref(base,fields[0].name),operator='not_null' if 'nonmissing' in text else 'is_null'))
        if left_out is not None:
            exclusion=excluded_filter(catalog,base,left_out)
            if any(f.field==exclusion.field for f in plan.filters):
                raise CoverageError(f'{exclusion.field.column} is both asked for and left out. Keep one.')
            plan.filters.append(exclusion)
            assumed.append((f'without {left_out.strip()}',f"leaves out {exclusion.field.table}.{exclusion.field.column} = {', '.join(map(str,exclusion.values))}; rows with no {spoken(exclusion.field.column)} are kept"))
        for f in plan.filters:
            if f.operator=='in':
                assumed.append((' or '.join(map(str,f.values)),f'any of these in {f.field.table}.{f.field.column}'))
        if plan.filters:
            plan.requested_operations.append('filters')
        if periods:
            plan.groupings.insert(0,QueryGrouping(field=date_field(catalog,base,question,plan.filters),grain=periods[0]))
            plan.requested_operations.append('calendar_grouping')
        # Detect date requests independently of whether a date column happened to match.
        if _date_request(text):
            plan.dates=[parse_dates(text,catalog,base,question,plan.filters)]
            if any(d.start and d.end and d.start>=d.end for d in plan.dates):
                raise CoverageError('The date window must end after it starts.')
            plan.requested_operations.append('date_window')
        if re.search(r'\b(on or after|before|after|join date|shipping date)\b',text) and not plan.dates:
            raise CoverageError('The requested timestamp comparison is not represented; specify both date roles.')
        # Unsupported predicates must not become unfiltered lookups.
        if re.search(r'\b(with|whose|where|at stage)\b',subject) and not plan.filters and not plan.dates or (' for ' in subject and not plan.measure and not plan.filters and not plan.dates):
            raise CoverageError('The requested condition could not be grounded. Specify its table, field, operator and value.')
        leftover=text.replace('on or after','on after')
        if between:
            leftover=leftover.replace(between[0],' ')
        if any(f.operator=='in' for f in plan.filters):
            leftover=re.sub(r'\bor\b',' ',leftover,count=max(len(f.values)-1 for f in plan.filters if f.operator=='in'))
        if re.search(r'\b(not|except|or|between)\b|[<>!=]',leftover):
            raise CoverageError('This predicate form needs an explicit supported condition; it will not be omitted.')
        plan.joins=joins_to(catalog,base,[*[g.field.table for g in plan.groupings],*[f.field.table for f in plan.filters]],text)
        for join in plan.joins:
            uses=[f for f in plan.filters if f.field.table==join.right_table]
            others=[j for j in plan.joins if j.left_table==join.right_table]
            if uses and all(f.operator=='not_in' for f in uses) and not others and not any(g.field.table==join.right_table for g in plan.groupings):
                join.optional=True
        if plan.joins:
            plan.requested_operations.append('relationships')
        if re.search(r'\b(top|most|heaviest|descending|ascending|break ties|breaking ties)\b',text.replace('at most','at maximum')):
            plan.requested_operations.append('ranking')
            raise CoverageError('Ranking and tie-breaking are represented but not resolved in this increment. Specify the ranking measure and tie keys.')
        limit_match=re.search(r'\b(?:limit|first|only|list|show)\s+(\d+)\b',text)
        if limit_match:
            limit=int(limit_match[1])
            if not 1<=limit<=5000 or plan.measure:
                raise CoverageError('Specify a row-list limit from 1 to 5000; aggregate/ranked limits need an explicit ranking definition.')
            plan.limit=limit
            plan.requested_operations.append('limit')
        # The digit in "gm v1" or "address2" belongs to a column name, not to a condition.
        unnamed=text
        for name in sorted({c.name for t in {base,*[j.right_table for j in plan.joins]} for c in catalog.tables[t].columns if re.search(r'\d',c.name)},key=len,reverse=True):
            unnamed=re.sub(r'\b'+r'[ _]*'.join(map(re.escape,words(name)))+r'\b',' ',unnamed)
        if re.search(r'\d',unnamed) and not (comparators or plan.dates or limit_match or has_numeric_equality):
            raise CoverageError('A numeric/date qualifier is not represented; specify its field/operator or date boundaries.')
        # Multiple explicitly mentioned fact tables without a represented join are unsupported.
        referenced={t for t in catalog.tables if tokens(t)<=tokens(subject)}
        referenced-=identified
        referenced={t for t in referenced if not any(tokens(t)<tokens(other) for other in referenced)}
        if plan.measure and plan.measure.distinct:
            # A bound FK identity is not an unrepresented join to its parent table.
            referenced-={k.target_table for k in catalog.tables[base].foreign_keys
                         if k.column==plan.measure.field.column and (tokens(k.target_table)==distinct_words or tokens(k.column)==distinct_words)}
        connected={base,*[j.right_table for j in plan.joins]}
        if referenced-connected:
            raise CoverageError('The requested related table condition is not represented; specify its join and inclusion/exclusion rule.')
        # Account for leftover content words rather than accepting an unknown adjective
        # as permission to return every row. This is bounded grammar coverage, not a
        # claim of complete natural-language understanding.
        grammar=tokens('show list give me all records rows data instances how many are there exist count number of total sum net average mean avg what was were much nonmissing missing null negative distinct unique different in on from during for between to through inclusive before after or and at least most greater less than over under heavier whose where is equals of the a an each day daily week weekly month monthly year yearly annual annually grouped including states with please break down amounts relationships ledger limit first only come came made did do we')
        known=set(grammar)|set(MONTHS)|equality_words|distinct_words|tokens(' '.join(str(v).casefold() for f in plan.filters for v in [f.value,*f.values] if v is not None))
        if plan.dates:
            known|=tokens(' '.join(m[0] for m in re.finditer(RELATIVE,text)))
        # "New users in March" are the ones whose row was created then.
        if re.search(r'\bnew\s+'+re.escape(spoken(base).split()[-1].rstrip('s')),text) and (plan.dates or periods):
            stamp=(plan.dates[0].field if plan.dates else plan.groupings[0].field)
            if stamp.table==base and tokens(stamp.column)&tokens('signup sign created create joined join registered registration added opened start started'):
                known.add('new')
                assumed.append((f'new {spoken(base)}',f'by {base}.{stamp.column}'))
        measured={base,*[g.field.table for g in plan.groupings]}
        for table in connected:
            known|=tokens(table)
            if table not in measured:
                # Joined only to filter: just the filtered field is represented.
                known|=tokens(' '.join(f.field.column for f in plan.filters if f.field.table==table))
                continue
            for column in catalog.tables[table].columns:
                known|=tokens(column.name)
        residual={w for w in tokens(subject)-known if not w.isdigit()}
        # Conditions may also follow the grouping ("by country excluding US"). Column
        # names there are only grounded as the groupings actually compiled.
        if grouping_match:
            tail_known=set(grammar)|set(MONTHS)|tokens('by per each and day date week month year last this')|tokens(' '.join(str(v).casefold() for f in plan.filters for v in [f.value,*f.values] if v is not None))
            if plan.dates:
                tail_known|=tokens(' '.join(m[0] for m in re.finditer(RELATIVE,text)))
            tail_known|=equality_words|distinct_words
            for g in plan.groupings:
                tail_known|=tokens(g.field.column)|tokens(g.field.table)
            # A relationship role ("destination zone") names the join key it selected.
            for join in plan.joins:
                for left,right in join.equalities:
                    tail_known|=tokens(left.column)|tokens(right.column)|tokens(join.left_table)|tokens(join.right_table)
            for f in plan.filters:
                tail_known|=tokens(f.field.column)
            for d in plan.dates:
                tail_known|=tokens(d.field.column)
            for table in connected:
                tail_known|=tokens(table)
            residual|={w for w in tokens(text[grouping_match.start():])-tail_known if not w.isdigit()}
        # Simple viewing/view morphology is shared by schema and ordinary prose.
        residual={w for w in residual if not (w.endswith('ing') and w[:-3] in known)}
        if residual:
            raise CoverageError('These requested terms are not grounded in the plan: '+', '.join(sorted(residual))+'. Rephrase them using the table and column names, or teach Veyra what they mean.')
        if m:=next((m for m in re.finditer(RELATIVE,text)),None) if plan.dates else None:
            assumed.append((m[0],f'{plan.dates[0].start} up to {plan.dates[0].end} (not included), UTC'))
        plan.assumptions=assumed
        sql=compile_query(plan)
        validate_coverage(plan,sql)
        filters={f'{f.field.table}.{f.field.column}':f.value for f in plan.filters if f.operator=='eq' and f.value is not None}
        query_plan=QueryPlan(intent='aggregation' if plan.measure else 'lookup',metric=plan.measure.function if plan.measure else None,
            dimensions=[g.field.column for g in plan.groupings],filters=filters,time_range='explicit_window' if plan.dates else None,
            relevant_tables=[base,*[j.right_table for j in plan.joins]],composition=plan)
        return SemanticResult(plan=query_plan,sql=sql)
    except (CoverageError,ValueError) as exc:
        if plan is not None:
            plan.unresolved_operations.append(str(exc))
        return SemanticResult(plan=QueryPlan(intent='unknown',composition=plan),clarification=str(exc),suggestions=getattr(exc,'suggestions',()))
