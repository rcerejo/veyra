"""A workspace's own words and definitions for its tables, columns and values.

Terms are vocabulary only. They rename a phrase to an identifier or stored value that
already exists; they cannot define a metric, a join or a condition. Metrics, dimensions and
segments are defined here too, and nowhere else (see contracts.py). All of it lives
beside the databases (never inside them), belong to one database and one schema, and
stop applying when that schema changes until someone reviews them.
"""
from contextlib import closing
from difflib import get_close_matches
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading

from app.database.mapping import MappedAdapter,MappingError,check_mappings,describe_roles
from app.database.registry import DatabaseRegistry
from app.query_engine.contracts import DefinitionError,Definitions,check_definitions
from app.query_engine.naming import ABBREVIATIONS,FUNCTION_WORDS,is_date_name,is_identifier,phrase,singular,tokens,words
from app.query_engine.planner import MONTHS
from app.schemas.context import ContextUpdate,ContextNote,ContextTerm,DatasetContext,DateChoice,Interpretation,ReviewItem

# Words the planner itself gives meaning to. Renaming one would change what a question asks.
RESERVED=FUNCTION_WORDS|set(MONTHS)|set('''after or not then than total sum net mean avg median top bottom most least fewest highest lowest largest biggest smallest best worst
    last this next before since between during through daily weekly monthly yearly day week month year today yesterday
    distinct unique different missing null equals where whose having without except excluding only first limit
    retention churn conversion funnel activation ratio fraction percent rate list show give tell compare'''.split())
PROSE=RESERVED|set('''what which who when why how was were did does do have has had been being there their its these those
    please can could would should you your our want need see find display break down each every much many
    exist existing row record data instance amount all common popular ranked make made makes come came bring brings brought get got us'''.split())
# Everyday names for the same kind of thing. Used only when a word is absent from the
# schema and exactly one table answers to a sibling; the reading is always reported.
SYNONYMS=[{'customer','client','user'},{'order','purchase'},{'product','item'},{'employee','staff','worker'},
    {'company','organization','organisation','business'},{'supplier','vendor'},{'invoice','bill'}]
_lock=threading.Lock()


class ContextError(ValueError):
    pass


class ContextConflict(ContextError):
    pass


def fingerprint(catalog):
    shape=[[t.name,[[c.name,c.data_type,c.primary_key] for c in t.columns],
            sorted([k.constraint_id,k.sequence,k.column,k.target_table,k.target_column] for k in t.foreign_keys)]
           for t in sorted(catalog.tables.values(),key=lambda t:t.name)]
    return hashlib.sha256(json.dumps(shape).encode()).hexdigest()


class ContextStore:
    def __init__(self,default_path):
        self.root=DatabaseRegistry(default_path).root
        self.folder=self.root/'.veyra-context'

    def _file(self,database):
        path=Path(database).resolve()
        if not path.is_relative_to(self.root):
            return None,path.name
        name=path.relative_to(self.root).as_posix()
        return self.folder/(hashlib.sha256(name.encode()).hexdigest()+'.json'),name

    def forget(self,database):
        """Drop what was taught about a deleted database, so a later file cannot inherit it."""
        file,_=self._file(database)
        if file is not None:
            file.unlink(missing_ok=True)
            file.with_suffix('.saved.json').unlink(missing_ok=True)

    def carry_over(self,adapter,catalog):
        """After a newer copy replaced a database, keep what was taught if all of it still fits."""
        file,_=self._file(adapter.path)
        if file is None or not file.is_file():
            return None
        saved=self.load(adapter.path,catalog)
        if not saved.stale:
            return 'Your words, descriptions and dashboard settings still apply.'
        stored=DatasetContext.model_validate_json(file.read_text(encoding='utf-8'))
        reason='something they describe is no longer there.'
        if all(len(getattr(saved,k))==len(getattr(stored,k)) for k in ('notes','dates','mappings')):
            try:
                self.save(adapter,catalog,ContextUpdate(database=saved.database,fingerprint=saved.fingerprint,version=saved.version,**{k:getattr(saved,k) for k in ('terms','notes','dates','mappings','metrics','dimensions','segments')}))
                return 'The tables changed, and your words, descriptions and dashboard settings still fit them.'
            except ContextError as exc:
                reason=str(exc)
        return f'The tables changed, so your words, descriptions and dashboard settings are paused until you review them in Schema Explorer: {reason}'

    def load(self,database,catalog):
        current=fingerprint(catalog)
        file,name=self._file(database)
        empty=DatasetContext(database=name,fingerprint=current)
        if file is None or not file.is_file():
            return empty
        try:
            saved=DatasetContext.model_validate_json(file.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            raise ContextError(f'The saved vocabulary for {name} cannot be read. Repair or remove {file.name} in the .veyra-context folder.') from None
        stale=saved.fingerprint!=current
        if stale:
            # What points at a removed table or column can never apply again, and would block review.
            columns={(t.name,c.name) for t in catalog.tables.values() for c in t.columns}
            saved=saved.model_copy(update={
                'notes':[n for n in saved.notes if n.table in catalog.tables and (n.column is None or (n.table,n.column) in columns)],
                'dates':[d for d in saved.dates if (d.table,d.column) in columns],
                'mappings':[m for m in saved.mappings if all((m.table,c) in columns for c in [*m.columns.values(),*[f.column for f in m.filters]])]})
        return saved.model_copy(update={'database':name,'stale':stale,'fingerprint':current})

    def save(self,adapter,catalog,update):
        file,name=self._file(adapter.path)
        if file is None:
            raise ContextError('Vocabulary can only be saved for databases in this workspace.')
        if update.database!=name:
            raise ContextConflict('A different database is connected now. Reload before saving.')
        if update.fingerprint!=fingerprint(catalog):
            raise ContextConflict('The database structure changed. Reload and review your words before saving.')
        check_terms(update.terms,catalog,adapter)
        check_notes(update.notes,catalog)
        check_dates(update.dates,catalog,adapter)
        try:
            check_definitions(update.metrics,update.dimensions,update.segments,catalog,lambda *place:has_value(adapter,*place),
                {_key(t.phrase):_meaning(t) for t in update.terms})
        except DefinitionError as exc:
            raise ContextError(str(exc)) from exc
        try:
            # An unchanged choice was checked when it was made; new data must not block other edits.
            before=self._reviewed(adapter,catalog)
            same=lambda items:[m.model_dump(exclude={'formats'}) for m in items]
            mappings=before if same(before)==same(update.mappings) else check_mappings(update.mappings,adapter)
        except MappingError as exc:
            raise ContextError(str(exc)) from exc
        with _lock:
            try:
                previous=self.load(adapter.path,catalog).version
            except ContextError:
                previous=update.version  # Saving a reviewed list replaces an unreadable file.
            if previous!=update.version:
                raise ContextConflict('Someone else changed this vocabulary. Reload before saving.')
            saved=DatasetContext(database=name,fingerprint=update.fingerprint,version=previous+1,terms=update.terms,notes=update.notes,dates=update.dates,mappings=mappings,
                metrics=update.metrics,dimensions=update.dimensions,segments=update.segments)
            self.folder.mkdir(parents=True,exist_ok=True)
            fd,temporary=tempfile.mkstemp(prefix='.saving-',dir=self.folder)
            try:
                with os.fdopen(fd,'w',encoding='utf-8') as handle:
                    handle.write(saved.model_dump_json(indent=2,exclude={'database_notes','review','date_choices','roles'}))
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary,file)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return saved


    def _reviewed(self,adapter,catalog):
        try:
            saved=self.load(adapter.path,catalog)
        except ContextError:
            return []
        return [] if saved.stale else saved.mappings

    def dashboard_adapter(self,adapter,catalog):
        """The connected database as the dashboards read it."""
        saved=self.load(adapter.path,catalog)
        return MappedAdapter(adapter.path,[] if saved.stale else saved.mappings)

    def overview(self,adapter,catalog):
        """Everything Schema Explorer shows, including which tables need a date choice."""
        context=self.describe(adapter,catalog)
        return context.model_copy(update={'date_choices':date_choices(adapter,catalog,context),
            'roles':describe_roles(list(catalog.tables.values()),context.mappings)})

    def describe(self,adapter,catalog):
        """The saved context plus what the database says about itself and what is still unclear."""
        saved=self.load(adapter.path,catalog)
        return with_documentation(saved,adapter,catalog)


def has_value(adapter,table,column,value):
    quoted=['"'+n.replace('"','""')+'"' for n in (column,table)]
    with closing(adapter._connect()) as connection:
        return connection.execute(f'SELECT 1 FROM {quoted[1]} WHERE {quoted[0]} = ? LIMIT 1',(value,)).fetchone() is not None


def definitions_in_force(context):
    return Definitions() if context.stale else Definitions(context.metrics,context.dimensions,context.segments)


def with_documentation(context,adapter,catalog):
    found=definition_notes(adapter.table_definitions(),catalog)
    context=context.model_copy(update={'database_notes':found})
    return context.model_copy(update={'review':unclear_columns(catalog,context)})


def definition_notes(definitions,catalog):
    """Read "-- comments" that the author left in CREATE TABLE, matched to their column."""
    notes=[]
    for table in catalog.tables.values():
        names={c.name.casefold():c.name for c in table.columns}
        seen=set()
        for line in definitions.get(table.name,'').splitlines():
            # A "--" inside a quoted default is data, so only comments after balanced quotes count.
            match=next((m for m in re.finditer('--',line) if line[:m.start()].count("'")%2==0 and line[:m.start()].count('"')%2==0),None)
            if match is None:
                continue
            text=line[match.end():].strip(' -')[:500].strip()
            code=line[:match.start()].strip()
            if not text:
                continue
            if re.match(r'create\s+table\b',code,re.I):
                column=None
            else:
                name=re.match(r'[("\[`,\s]*(\w+)',code)
                column=names.get(name[1].casefold()) if name else None
                if column is None:
                    continue
            if column not in seen:
                seen.add(column)
                notes.append(ContextNote(table=table.name,column=column,text=text))
    return notes


def active_notes(context):
    """Descriptions in force. A person's note replaces the database's own comment."""
    if context is None:
        return []
    merged={(n.table,n.column):n for n in context.database_notes}
    if not context.stale:
        merged.update({(n.table,n.column):n for n in context.notes})
    return list(merged.values())


# Short words that are ordinary names, not codes.
PLAIN=set('id key url sku age tax fee day zip ip vat usd eur gbp cad aud on at is has to of by no in up utc pct sms css html csv pdf my ms kg cm km mb gb'.split())|set(ABBREVIATIONS)
VAGUE=set('type status value code flag data info level score rate result other misc field attribute attr metric val var col column'.split())


def unclear_columns(catalog,context):
    documented={(n.table,n.column) for n in active_notes(context)}|{(t.table,t.column) for t in context.terms if t.value is None}
    items=[]
    for table in catalog.tables.values():
        linked={k.column for k in table.foreign_keys}
        for column in table.columns:
            if (table.name,column.name) in documented:
                continue
            parts=words(column.name)
            codes=[p for p in parts if p not in PLAIN and (re.fullmatch(r'[a-z]{0,4}\d+',p) or len(p)<=2 or not re.search('[aeiouy]',p))]
            if codes:
                items.append((0,table.name,column.name,f'"{codes[0]}" is not a word people would recognise.'))
            elif is_identifier(column.name) and not column.primary_key and column.name not in linked:
                target=next((t for t in catalog.tables if t!=table.name and tokens(t)==tokens(column.name)-{'id','key'}),None)
                if target:
                    items.append((1,table.name,column.name,f'Looks like a link to {target}, but the database does not declare it, so questions cannot combine the two tables.'))
            elif len(parts)==1 and parts[0] in VAGUE:
                items.append((2,table.name,column.name,f'"{column.name}" alone does not say what it measures or which values it holds.'))
    return [ReviewItem(table=t,column=c,reason=r) for _,t,c,r in sorted(items,key=lambda i:i[0])]


def date_choices(adapter,catalog,context):
    chosen={d.table:d.column for d in context.dates}
    found=[]
    for table in catalog.tables.values():
        named=[c.name for c in table.columns if is_date_name(c.name)]
        text=[c.name for c in table.columns if c.name not in named and not is_identifier(c.name)
              and any(t in c.data_type.casefold() for t in ('char','text','date','time','unknown'))][:40]
        dated=[]
        if text:
            # Names such as session_start hide a date; a few stored values reveal it.
            with closing(adapter._connect()) as connection:
                quote=lambda n:'"'+n.replace('"','""')+'"'
                rows=connection.execute(f"SELECT {','.join(f'SUBSTR({quote(c)},1,40)' for c in text)} FROM {quote(table.name)} LIMIT 50").fetchall()
            for i,name in enumerate(text):
                values=[str(r[i]) for r in rows if r[i] is not None]
                if values and all(re.match(r'\d{4}-\d{2}-\d{2}(?:$|[T ])',v) for v in values):
                    dated.append(name)
        columns=[c.name for c in table.columns if c.name in {*named,*dated,chosen.get(table.name)}]
        if len(columns)>1 or table.name in chosen or columns and not named:
            found.append(DateChoice(table=table.name,columns=columns))
    return found


def check_dates(dates,catalog,adapter):
    from app.query_engine.compositional import CoverageError,ref
    from app.query_engine.temporal import validate_timestamp_column
    seen=set()
    for choice in dates:
        table=catalog.tables.get(choice.table)
        if table is None or choice.column not in {c.name for c in table.columns}:
            raise ContextError(f'There is no column {choice.table}.{choice.column}.')
        if choice.table in seen:
            raise ContextError(f'{choice.table} has two default dates. Choose one.')
        seen.add(choice.table)
        try:
            validate_timestamp_column(adapter,ref(choice.table,choice.column))
        except CoverageError as exc:
            raise ContextError(f'{choice.table}.{choice.column} cannot be the default date. {exc}') from exc


def date_readings(composition,catalog):
    """Report a default date that was applied, as with any other assumed meaning."""
    from app.query_engine.temporal import temporal_fields
    readings=[]
    for field in temporal_fields(composition) if composition else []:
        rivals=[c for c in catalog.tables[field.table].columns if is_date_name(c.name) and c.name!=field.column]
        if catalog.date_defaults.get(field.table)==field.column and rivals:
            readings.append(Interpretation(phrase=f'dates for {field.table}',meaning=f'{field.table}.{field.column}',source='workspace'))
    return readings


def check_notes(notes,catalog):
    seen=set()
    for note in notes:
        table=catalog.tables.get(note.table)
        if table is None:
            raise ContextError(f'There is no table named {note.table}.')
        if note.column is not None and note.column not in {c.name for c in table.columns}:
            raise ContextError(f'{note.table} has no column named {note.column}.')
        if (note.table,note.column) in seen:
            raise ContextError(f'{note.table}{"."+note.column if note.column else ""} is described twice. Keep one description.')
        seen.add((note.table,note.column))


def documented_matches(question,catalog,context):
    """Find unknown question words inside descriptions.

    A description is evidence for a suggestion, never permission to answer: prose such as
    "not the same as turnover" would otherwise be read as a definition.
    """
    rewrites=[]
    hints=[]
    notes=active_notes(context)
    for word in unknown_words(question,catalog):
        places=[n for n in notes if singular(word.casefold()) in tokens(n.text.casefold())]
        if not 1<=len(places)<=3:
            continue
        names=[n.table+('.'+n.column if n.column else '') for n in places]
        hints.append(f'"{word}" appears in the description of {" and ".join(names)}.')
        for note in places:
            term=ContextTerm.model_construct(phrase=word,table=note.table,column=note.column,value=None)
            rewrites.append(re.sub(r'\b'+re.escape(word)+r'\b',lambda _:_replacement(term,catalog),question))
    return rewrites,hints


def _key(text):
    return tuple(singular(w) for w in words(text.casefold()))


def check_terms(terms,catalog,adapter):
    taken={}
    names={_key(phrase(t)):t for t in catalog.tables}
    for table in catalog.tables.values():
        names.update({_key(phrase(c.name)):f'{table.name}.{c.name}' for c in table.columns})
    for term in terms:
        key=_key(term.phrase)
        if not key:
            raise ContextError('A word or phrase needs at least one letter or number.')
        if set(key)<={singular(w) for w in RESERVED}|RESERVED or all(k.isdigit() for k in key):
            raise ContextError(f'"{term.phrase}" already has a meaning in questions. Choose a more specific phrase.')
        if key in taken:
            raise ContextError(f'"{term.phrase}" is defined twice. Each phrase can mean one thing.')
        taken[key]=term
        table=catalog.tables.get(term.table)
        if table is None:
            raise ContextError(f'There is no table named {term.table}.')
        if term.column is not None and term.column not in {c.name for c in table.columns}:
            raise ContextError(f'{term.table} has no column named {term.column}.')
        if key in names and term.value is None:
            raise ContextError(f'"{term.phrase}" is already the name of {names[key]}.')
        if term.value is not None:
            with closing(adapter._connect()) as connection:
                quoted=['"'+n.replace('"','""')+'"' for n in (term.column,term.table)]
                found=connection.execute(f'SELECT 1 FROM {quoted[1]} WHERE {quoted[0]} = ? LIMIT 1',(term.value,)).fetchone()
            if not found:
                raise ContextError(f'{term.table}.{term.column} has no value "{term.value}". Values must match the data exactly.')
    values={}
    for term in terms:
        if term.value is not None:
            place=values.setdefault(term.value.casefold(),(term.table,term.column))
            if place!=(term.table,term.column):
                raise ContextError(f'"{term.value}" is mapped to both {".".join(place)} and {term.table}.{term.column}. Keep one.')


def _meaning(term):
    if term.value is not None:
        return f'{term.table}.{term.column} = {term.value}'
    return f'{term.table}.{term.column}' if term.column else f'the {term.table} table'


def _replacement(term,catalog):
    if term.value is not None:
        return term.value
    if term.column is None:
        return phrase(term.table)
    shared=sum(any(_key(phrase(c.name))==_key(phrase(term.column)) for c in t.columns) for t in catalog.tables.values())>1
    return (phrase(term.table)+' ' if shared else '')+phrase(term.column)


def vocabulary(catalog):
    known=set()
    for table in catalog.tables.values():
        known|=tokens(table.name)
        for column in table.columns:
            known|=tokens(column.name)
    for columns in catalog.samples.values():
        for values in columns.values():
            for value in values:
                known|=tokens(str(value).casefold())
    return known


def interpret(question,catalog,context=None,fixed=()):
    """Rewrite known phrases to schema names; report every reading that was applied."""
    terms={}
    if context and not context.stale:
        for term in context.terms:
            terms[_key(term.phrase)]=(_replacement(term,catalog),_meaning(term),'workspace',term)
    # Quoted text is a literal value and is never reinterpreted, and neither is a defined name.
    quoted=[*fixed,*[m.span() for m in re.finditer(r'"[^"]*"|(?<!\w)\'[^\']*\'(?!\w)',question)]]
    found=[(singular(m[0].casefold()),m.start(),m.end()) for m in re.finditer(r'[A-Za-z0-9_]+',question)
           if not any(a<=m.start()<b for a,b in quoted)]
    known=vocabulary(catalog)
    tables={}
    for name in catalog.tables:
        if len(tokens(name))==1:
            tables.setdefault(next(iter(tokens(name))),[]).append(name)
    longest=max((len(k) for k in terms),default=1)
    output=[]
    applied=[]
    position=0
    i=0
    while i<len(found):
        chosen=None
        for width in range(min(longest,len(found)-i),0,-1):
            entry=terms.get(tuple(w for w,_,_ in found[i:i+width]))
            if entry and re.fullmatch(r'[\s\-/&\']*',''.join(question[found[j][2]:found[j+1][1]] for j in range(i,i+width-1))):
                chosen=(width,entry)
                break
        word=found[i][0]
        if chosen is None and word not in known and word not in PROSE:
            siblings={s for group in SYNONYMS if word in group for s in group if s!=word}
            matches=[t for s in siblings for t in tables.get(s,[])]
            if len(matches)==1:
                chosen=(1,(phrase(matches[0]),f'the {matches[0]} table','built_in',None))
        if chosen is None:
            i+=1
            continue
        width,(replacement,meaning,source,term)=chosen
        start,end=found[i][1],found[i+width-1][2]
        if (term is None or term.value is None) and re.search(r'(?:\b(?:is|equals)|=)\s*$',question[:start]):
            i+=width  # The right-hand side of an equality is data, not a field name.
            continue
        output.append(question[position:start]+replacement)
        position=end
        reading=Interpretation(phrase=question[start:end],meaning=meaning,source=source)
        if reading not in applied:
            applied.append(reading)
        if term is not None and term.value is not None:
            sampled=catalog.samples.setdefault(term.table,{}).setdefault(term.column,[])
            if term.value not in sampled:
                sampled.append(term.value)
            catalog.bindings[term.value.casefold()]=(term.table,term.column)
        i+=width
    return ''.join(output)+question[position:],applied


def unknown_words(question,catalog):
    """Words that name nothing in this database and that the planner does not use."""
    known=vocabulary(catalog)|{singular(w) for w in PROSE}|PROSE
    text=re.sub(r'"[^"]*"','',question)
    return list(dict.fromkeys(w for w in re.findall(r'[A-Za-z][A-Za-z0-9]*',text)
                              if len(w)>2 and singular(w.casefold()) not in known and w.casefold() not in known))[:5]


def suggestions(question,catalog,plans,first=()):
    """Offer only questions this planner can actually answer on this database."""
    options=list(first)
    names=sorted({w for t in catalog.tables.values() for w in [*words(t.name),*[w for c in t.columns for w in words(c.name)]] if len(w)>3})
    corrected=question
    for word in unknown_words(question,catalog):
        close=get_close_matches(word.casefold(),names,1,.8)
        if close:
            corrected=re.sub(r'\b'+re.escape(word)+r'\b',close[0],corrected)
    if corrected!=question:
        options.append(corrected)
    if re.search(r'\b(?:top|best|biggest|most valuable|leading)\b',question,re.I) and not re.search(r'\bby\b',question,re.I):
        # "Top 5 customers" lacks only a measure, so offer the ones this data has.
        from app.query_engine.compositional import numeric_fields
        from app.query_engine.ranking import ADDITIVE
        base=re.sub(r'^(?:which|what|who) (?:is|are) (?:the |our |my )?','',corrected.rstrip('?.! '),flags=re.I)
        base=re.sub(r'\b(?:best|biggest|most valuable|leading)\b','top 10',base,flags=re.I) if not re.search(r'\btop\b',base,re.I) else base
        options+=[f'{base} by {phrase(c.name)}' for t in catalog.tables for c in numeric_fields(catalog,t) if tokens(c.name)&ADDITIVE]
        options+=[f'{base} by number of {phrase(t.name)}' for t in catalog.tables.values() if t.foreign_keys]
    asked=tokens(question.casefold())
    ranked=sorted(catalog.tables.values(),key=lambda t:-sum(len(tokens(n)&asked) for n in (t.name,*[c.name for c in t.columns])))
    for table in ranked[:3]:
        columns=sorted(catalog.samples.get(table.name,{}),key=lambda c:-len(tokens(c)&asked))
        if columns:
            options.append(f'Count {phrase(table.name)} by {phrase(columns[0])}')
        options.append(f'How many {phrase(table.name)} are there?')
    result=[]
    for option in dict.fromkeys(options):
        if plans(option):
            result.append(option)
        if len(result)==3:
            break
    return result
