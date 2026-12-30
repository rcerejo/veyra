from __future__ import annotations

import logging
import time
import sqlite3
import re
from datetime import datetime
import sqlglot
from sqlglot import exp
from starlette.concurrency import run_in_threadpool

from app.ai.ollama import ModelReplyError, OllamaClient
from app.core.config import Settings
from app.database.schema import SchemaCatalog
from app.database.sqlite import SQLiteAdapter
from app.database.registry import DatabaseRegistry
from app.database.mapping import MappedAdapter, quoted
from app.query_engine import clock
from app.query_engine.analysis import Compiler, PlanError, compile_analysis, shift, slug
from app.query_engine.context import ContextError, ContextStore, active_notes, definitions_in_force, fingerprint, date_readings, documented_matches, interpret, suggestions, unknown_words
from app.query_engine.naming import is_date_name, is_identifier, phrase
from app.query_engine.planner import MONTHS, deterministic_sql, plan_question
from app.query_engine.ranking import tie_note
from app.query_engine.contracts import DefinitionError, Definitions
from app.query_engine.reading import Reader, Unread, from_composition
from app.query_engine.semantic import _date_column
from app.query_engine.telling import gap_notes, labels as analysis_labels, reading as restate, scope as analysis_scope, tell, tell_rows
from app.query_engine import everyday
from app.query_engine.rereading import describe, doubts
from app.query_engine.compositional import validate_coverage, CoverageError, ref
from app.query_engine.temporal import temporal_fields,validate_timestamp_column
from app.query_engine.validator import UnsafeQueryError, validate_sql
from app.schemas.analysis import Conversation, Definition
from app.schemas.query import ClarificationResponse, Interpretation, QueryMetadata, QueryPlan, QueryRequest, QueryResponse, Reading

logger = logging.getLogger('veyra.questions')


class QueryService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.adapter = SQLiteAdapter(DatabaseRegistry(settings.database_path).active_path())
        self.context = ContextStore(settings.database_path)
        self.ollama = OllamaClient(settings.ollama_url, settings.ollama_model,settings.sql_examples_path)

    async def ask(self, request: QueryRequest) -> QueryResponse | ClarificationResponse:
        started = time.perf_counter()
        response = await self._answer(request)
        answered = isinstance(response, QueryResponse)
        if answered:
            try:
                response = response.model_copy(update={'reading': self._reading(request, response)})
            except Exception as exc:  # The answer stands without it. The screen says that it was not checked.
                logger.error('reading_failed type=%s', type(exc).__name__)
        # Enough to see what goes unanswered and why, without the question or any data.
        logger.info('outcome=%s route=%s definitions=%s continued=%s doubts=%s duration_ms=%.2f', 'answered' if answered else response.kind,
            (response.metadata.source if response.plan.analysis or response.metadata.source != 'semantic' else 'schema') if answered else '-',
            ','.join(d.id for d in response.definitions) or '-' if answered else '-', response.continued if answered else bool(request.conversation), len(response.reading.doubts) if answered and response.reading else '-', (time.perf_counter() - started) * 1000)
        return response

    def _reading(self, request, response):
        """The question as it was read, and whether the query that ran leaves any of it out."""
        plan = response.plan.analysis or (response.conversation.analysis if response.scope and response.conversation else None)
        known = Definitions(self.known.metrics.values(), self.known.dimensions, self.known.segments, plan.local if plan else ())
        called = lambda item: [item.name, *item.also_called]
        used = [*dict.fromkeys([*(plan.metrics if plan else []), *[d.id for d in response.definitions]])]
        names = [n for m in used for n in [*called(known[m]), known[m].description]]
        names += [n for d in known.dimensions if any(f'"{c.split(".", 1)[1]}"' in response.sql for c in d.columns) for n in called(d)]
        names += [n for g in known.segments if all(f"'{v}'" in response.sql for v in g.values) for n in called(g)]
        # A model's rewording is what has to be checked, so it does not count as an explanation.
        said = [text for i in response.interpretations if i.source != 'model' for text in (i.phrase, i.meaning)]
        found = doubts(request.question, response.sql, said, names, clock.today(), response.continued, [called(known[m]) for m in plan.metrics] if plan else ())
        return Reading(text=restate(plan, known) if plan else describe(response.sql), doubts=found)

    async def _answer(self, request: QueryRequest) -> QueryResponse | ClarificationResponse:
        self.reword = False
        response = await self._ask(request)
        if self.reword and await self.ollama.available():
            return await self._reworded(request, response)
        return response

    async def _reworded(self, request, declined):
        """Let the model put a declined question in words the checked planner knows.

        The model never supplies SQL here. Small models swap
        "lowest" for "top" and invent dates, so a rewording is answered only if it keeps every
        meaningful word and adds none. Any other harmless-looking one is offered to choose.
        """
        catalog, _ = await run_in_threadpool(self._catalog)
        try:
            drafts = await self.ollama.reword(request.question, catalog.prompt_context())
        except ModelReplyError:
            return declined
        offers = []
        for draft in drafts[:4]:
            if draft.casefold() == request.question.casefold():
                continue
            lost, added, other = everyday.changed_meaning(request.question, draft, catalog)
            # A number or month nobody mentioned is made up, so it is not even worth offering.
            if lost or any(w in MONTHS or re.search(r'\d', w) for w in added):
                continue
            answer = await self._ask(QueryRequest(question=draft, apply_filters=request.apply_filters))
            if not isinstance(answer, QueryResponse):
                continue
            if not added and not other:
                reading = Interpretation(phrase=request.question, meaning=draft, source='model')
                return answer.model_copy(update={'question': request.question, 'interpretations': [reading, *answer.interpretations]})
            offers.append(draft)
        if not offers:
            return declined
        return declined.model_copy(update={'suggestions': list(dict.fromkeys([*offers, *declined.suggestions]))[:4]})

    def _catalog(self):
        catalog = SchemaCatalog(self.adapter.discover_schema(), self.adapter.profile_values(sample_limit=50))
        context = self.context.describe(self.adapter, catalog)
        catalog.descriptions = {(n.table, n.column): n.text for n in active_notes(context)}
        if not context.stale:
            catalog.date_defaults = {d.table: d.column for d in context.dates}
            for place in {p for d in context.dimensions for p in d.columns}:
                # Someone chose this column to split by, so its values can be named in questions.
                table, column = place.split('.', 1)
                if column not in catalog.samples.get(table, {}):
                    rows = self.adapter.execute_readonly(f'SELECT DISTINCT {quoted(column)} AS v FROM {quoted(table)} WHERE {quoted(column)} IS NOT NULL LIMIT 201', 201, 8)[1]
                    if len(rows) <= 200:
                        catalog.samples.setdefault(table, {})[column] = [row['v'] for row in rows]
        return catalog, context

    def starters(self) -> list[str]:
        """Questions this database can answer now, for someone who does not know it yet."""
        catalog, _ = self._catalog()
        return everyday.starters(catalog)

    async def _ask(self, request: QueryRequest) -> QueryResponse | ClarificationResponse:
        """Answer from the workspace's definitions and the conversation, or else from the plain schema."""
        if re.match(r'^\W*(?:please\s+|can you\s+)?(delete|update|insert|alter|truncate|attach|detach|pragma|vacuum|create table|drop (?:table|database|index|view)|drop)\b(?!\s+(?:the |that )?[\w ]*\b(?:filter|condition|restriction|limit)s?\b)',request.question,re.IGNORECASE):
            return ClarificationResponse(question=request.question,message='VEYRA supports read-only analysis. Data modification requests cannot be executed.',suggestions=[],kind='unsupported',conversation=request.conversation)
        if re.fullmatch(r'\W*(?:start(?:ing)? over|start (?:again|fresh)|reset|new (?:question|topic)|clear|forget (?:that|it|everything))\W*', request.question, re.IGNORECASE):
            return ClarificationResponse(question=request.question, message='Started fresh. The next question stands on its own.', suggestions=[])
        started = time.perf_counter()
        catalog, context = await run_in_threadpool(self._catalog)
        known = self.known = definitions_in_force(context)
        seal = {'database': context.database, 'fingerprint': context.fingerprint}
        # A plan made for another database, or for tables that have changed since, is not continued.
        previous = request.conversation if request.conversation and all(getattr(request.conversation, k) == v for k, v in seal.items()) else None
        if previous:
            try:
                compile_analysis(previous.analysis, catalog, known, clock.today())
            except PlanError:
                previous = None  # A definition it used was changed since, or it was not made here.
        defined = await run_in_threadpool(Reader(request.question, catalog, known, clock.today()).find_metrics_only)
        # Everything below plans the question in the database's own words.
        asked, interpretations = interpret(request.question, catalog, context, defined)
        asked = re.sub(r'(?<![\d.])(\s?)%(?!\w)', r'\1percent', asked)
        reader = Reader(asked, catalog, known, clock.today(), previous.analysis if previous else None, lambda place, bare: self._years_of(place, bare))
        plan = trouble = None
        try:
            plan = await run_in_threadpool(reader.read)
        except Unread as exc:
            trouble = exc
        except DefinitionError as exc:
            trouble = Unread(str(exc))
        if not (reader.defined or reader.follows):
            answer = await self._schema_answer(request, catalog, context, asked, interpretations, started) if not (plan and (plan.grain == 'weekday' or plan.show in ('mean', 'share'))) else None
            if isinstance(answer, QueryResponse):
                if plan and self._other_dates(answer.plan.composition, plan):
                    answer = None  # The two readings of the period differ. The one that reads every period the same way is used.
            if isinstance(answer, QueryResponse):
                same = from_composition(answer.plan.composition if not answer.composite else None, catalog, known)
                follow = same or plan
                keep = Conversation(**seal, analysis=follow) if follow else None
                return answer.model_copy(update={'conversation': keep, 'answer': tell_rows(answer.columns, answer.rows, answer.labels),
                    'scope': analysis_scope(same, Definitions(known.metrics.values(), known.dimensions, known.segments, same.local)) if same else []})
            if answer is not None and plan is None and not (trouble and (trouble.options or previous)):
                return answer.model_copy(update={'conversation': request.conversation})
        if plan is not None:
            try:
                response = await run_in_threadpool(self._analysis, request, plan, reader, catalog, known, interpretations, started)
                self.reword = False
                return response.model_copy(update={'conversation': Conversation(**seal, analysis=plan)})
            except (PlanError, CoverageError) as exc:
                if not (reader.defined or reader.follows) and answer is not None:
                    return answer.model_copy(update={'conversation': request.conversation})
                trouble = Unread(str(exc), 'unsupported' if isinstance(exc, PlanError) else 'unclear')
        elif reader.follows is False and request.conversation and previous is None and trouble is None:
            trouble = Unread('The database changed since the last answer. Ask the whole question again.')
        readings = [*interpretations, *[Interpretation(phrase=p, meaning=m, source='built_in') for p, m in reader.readings]]
        return ClarificationResponse(question=request.question, message=str(trouble), suggestions=trouble.options, interpretations=readings,
            unknown_words=trouble.unknown, kind=trouble.kind, conversation=request.conversation)

    def _analysis(self, request, plan, reader, catalog, known, interpretations, started):
        """Run one checked plan and describe what came back."""
        today = clock.today()
        sql, used, dated = compile_analysis(plan, catalog, known, today)
        if filtered := self._filtered(sql, catalog, request.apply_filters):
            sql, used, dated = compile_analysis(plan, catalog, known, today, filtered)
        for place in dated:
            validate_timestamp_column(self.adapter, ref(*place.split('.', 1)))
        validated = validate_sql(sql, catalog)
        shown, applied, skipped = self._scope(validated, catalog, request.apply_filters)
        columns, rows, truncated = self.adapter.execute_readonly(shown, self.settings.max_result_rows, self.settings.query_timeout_seconds)
        every = Definitions(known.metrics.values(), known.dimensions, known.segments, plan.local)
        notes = [f"Returned {len(rows)} row{'s' if len(rows) != 1 else ''} from a validated, read-only query."]
        own = {r.column for m in used for r in every[m].only}
        if any(s.split('.')[-1] not in own for s in skipped):
            notes.append(f"Your saved filter on {' and '.join(skipped)} was not applied, because the question is about it.")
        for window in filter(None, (plan.window, plan.compare)):
            if window.start and window.end and window.start <= today.isoformat() and window.end > shift(today.isoformat(), 'day', 1):
                notes.append(f"{window.label[:1].upper()}{window.label[1:]} is not over: it holds the days up to {today.isoformat()} only.")
        if not rows or len(rows) == 1 and all(v in (None, 0) for v in rows[0].values()):
            notes.append(self._span(validated, catalog))
        if plan.rank and plan.rank.limit and not plan.rank.within and plan.show not in ('top_share', 'group_share') and len(rows) == plan.rank.limit:
            wider = plan.model_copy(update={'rank': plan.rank.model_copy(update={'limit': plan.rank.limit + 1})})
            more = self.adapter.execute_readonly(self._scope(validate_sql(compile_analysis(wider, catalog, known, today, filtered)[0], catalog), catalog, request.apply_filters)[0], plan.rank.limit + 1, self.settings.query_timeout_seconds)[1]
            by = {'change': 'change', 'percent': 'change_percent'}.get(plan.rank.by, 'share_percent' if plan.show == 'share' else slug(plan.metrics[0]))
            if len(more) > len(rows) and more[-1][by] == rows[-1][by]:
                notes.append('There is a tie at the cut-off, so others have the same figure as the last row shown.')
        if missing := Compiler(plan, catalog, known, today, filtered).without_any():
            count = self.adapter.execute_readonly(self._scope(validate_sql(missing, catalog), catalog, request.apply_filters)[0], 1, self.settings.query_timeout_seconds)[1][0]['missing']
            if count and count > 0:
                notes.append(f"{count} more in {phrase(plan.splits[0].columns[0].split('.')[0])} had nothing at all, so {'it is' if count == 1 else 'they are'} not ranked.")
        backwards = []
        for m, window, pairs in Compiler(plan, catalog, known, today, filtered).gaps():
            left, turned = gap_notes(every[m], self.adapter.execute_readonly(self._scope(validate_sql(pairs, catalog), catalog, request.apply_filters)[0], 1, self.settings.query_timeout_seconds)[1][0], window if plan.compare else None, plan.show == 'group_share')
            notes += left
            backwards += turned
            if left and every[m].first and (plan.grain or window != plan.window):
                notes.append('Recent periods can look quicker than they are, because those still waiting are not counted yet.')
        listed = []
        for m in [*plan.metrics, *used, *[x for m in plan.metrics for x in (every[m].of, every[m].by, every[m].minus) if x]]:
            if every[m].description and m not in [d.id for d in listed]:
                listed.append(Definition(id=m, name=every[m].name, description=every[m].description))
        tables = sorted({t.name for t in catalog.tables.values() if f'"{t.name}"' in validated})
        return QueryResponse(
            question=request.question, sql=shown, columns=columns, rows=rows,
            plan=QueryPlan(intent='trend' if plan.grain else 'aggregation', metric=every[plan.metrics[0]].name, dimensions=[s.name for s in plan.splits], time_range=plan.window.label if plan.window else None, relevant_tables=tables, analysis=plan),
            metadata=QueryMetadata(source='semantic', duration_ms=round((time.perf_counter() - started) * 1000, 2), row_count=len(rows), truncated=truncated),
            explanation=' '.join(filter(None, notes)), interpretations=[*interpretations, *[Interpretation(phrase=p, meaning=m, source='built_in') for p, m in reader.readings]],
            labels={k: v for k, v in analysis_labels(plan, every).items() if k in columns}, filters_applied=applied,
            answer=' '.join([tell(plan, every, rows, today), *backwards]), definitions=listed, scope=analysis_scope(plan, every), continued=reader.follows)

    @staticmethod
    def _other_dates(old, plan):
        if old is None or plan.compare or plan.grain or not plan.window:
            return False
        return {(d.start, d.end) for d in old.dates} != {(plan.window.start, plan.window.end)}

    def _filtered(self, sql, catalog, wanted):
        """Tables with a saved row filter that this question leaves in force."""
        try:
            saved = self.context.load(self.adapter.path, catalog)
        except ContextError:
            return []
        if not wanted or saved.stale:
            return []
        named = {c.name.casefold() for c in sqlglot.parse_one(sql, read='sqlite').find_all(exp.Column)}
        tables = [m.table for m in saved.mappings]
        return [m.table for m in saved.mappings if tables.count(m.table) == 1 and any(f.column.casefold() not in named for f in m.filters)]

    def _years_of(self, place, bare):
        """The years whose data holds a month, quarter or day that was named without one."""
        table, column = place.split('.', 1)
        kind, number = bare[:2]
        low, high = {'month': (number, number), 'day': (number, number), 'quarter': (number * 3 - 2, number * 3), 'half': (number * 6 - 5, number * 6)}[kind]
        name = quoted(column)
        rows = self.adapter.execute_readonly(f"SELECT DISTINCT STRFTIME('%Y', {name}) AS y FROM {quoted(table)} WHERE CAST(STRFTIME('%m', {name}) AS INTEGER) BETWEEN {int(low)} AND {int(high)} AND DATE({name}) <= '{shift(clock.today().isoformat(), 'day', 1)}'", 200, 8)[1]
        return [int(r['y']) for r in rows if r['y']]

    async def _schema_answer(self, request, catalog, context, asked, interpretations, started):
        """Questions about the tables themselves, in the database's own words."""
        def clarify(message, suggest=False, first=(), page=None):
            plans = lambda option: everyday.plan_question(option, catalog).result.sql is not None
            rewrites, hints = documented_matches(asked, catalog, context)
            message = ' '.join([message, *hints])
            first = [*rewrites, *first]
            return ClarificationResponse(question=request.question, message=message, interpretations=interpretations,
                unknown_words=[] if page else unknown_words(asked, catalog), page=page,
                suggestions=suggestions(asked, catalog, plans, first) if suggest else [])
        if everyday.is_greeting(asked):
            return await run_in_threadpool(clarify, 'Ask about your data in plain words: how many, how much, by what, and when. Here are questions this database can answer.', True)
        sql = deterministic_sql(asked)
        # Templates already refuse words they do not cover; symbols are not words.
        if re.search(r'[<>=]|!=',asked):
            sql=None
        # Templates have fixed dates, so they step aside where the workspace chose another.
        if sql is not None and any(re.search(rf'\b{re.escape(t)}\b', sql) and not re.search(rf'\b{re.escape(c)}\b', sql)
                and any(is_date_name(o.name) and re.search(rf'\b{re.escape(o.name)}\b', sql) for o in catalog.tables[t].columns)
                for t, c in catalog.date_defaults.items()):
            sql = None
        if sql is not None:
            try:
                validate_sql(sql,catalog)
            except UnsafeQueryError:
                # Demo-specific templates must not override an unfamiliar schema.
                sql=None
        answer = None
        if sql is None:
            answer = await run_in_threadpool(everyday.plan_question, asked, catalog)
        months = everyday.bare_months(asked)
        found = sql or (answer and answer.result.sql)
        if months and found:
            # "March" means the March in the data, not the one in this year's calendar.
            years = await run_in_threadpool(self._years, found, months, catalog)
            if len(years) == 1:
                interpretations.append(Interpretation(phrase=months[0][1], meaning=f'{months[0][1].capitalize()} {years[0]}, the only one in this data', source='built_in'))
                asked = everyday.with_year(asked, years[0])
                sql = deterministic_sql(asked) if sql is not None else None
                if sql is None:
                    answer = await run_in_threadpool(everyday.plan_question, asked, catalog)
            elif years:
                return await run_in_threadpool(clarify, f"This data has {months[0][1].capitalize()} in {', '.join(years[:-1])} and {years[-1]}. Which year do you mean?", True, [everyday.with_year(asked, y) for y in reversed(years)])
            else:
                span = await run_in_threadpool(self._span, found, catalog)
                return await run_in_threadpool(clarify, f"There is nothing dated in {months[0][1].capitalize()}. {span}", True)
        parts, labels = [], {}
        if sql is not None:
            plan = plan_question(asked)
            source = "deterministic"
        else:
            semantic, parts, labels = answer.result, answer.parts, answer.labels
            interpretations = [*interpretations, *[Interpretation(phrase=p, meaning=m, source='built_in') for p, m in answer.readings]]
            plan = semantic.plan
            sql = semantic.sql
            source = "semantic"
            if sql is None and everyday.span_question(asked) and (sql := everyday.data_span(catalog)):
                plan = plan.model_copy(update={'intent': 'schema', 'composition': None})
            elif sql is None and (place := everyday.elsewhere(asked)):
                return await run_in_threadpool(clarify, place[1], True, (), place[0])
            if sql is None and semantic.clarification:
                self.reword = True
                return await run_in_threadpool(clarify, semantic.clarification, True, semantic.suggestions)
            if sql is not None and any(temporal_fields(p) for p in parts):
                try:
                    for field in [f for p in parts for f in temporal_fields(p)]:
                        await run_in_threadpool(validate_timestamp_column,self.adapter,field)
                except CoverageError as exc:
                    return clarify(str(exc))
            elif sql is not None and plan.time_range and plan.relevant_tables:
                table=plan.relevant_tables[0]
                column=(plan.composition.dates[0].field.column if plan.composition and plan.composition.dates else _date_column(catalog,table))
                if column:
                    quoted_table=table.replace('"','""')
                    quoted_column=column.replace('"','""')
                    _,sample,_=await run_in_threadpool(self.adapter.execute_readonly,f'SELECT "{quoted_column}" AS value FROM "{quoted_table}" WHERE "{quoted_column}" IS NOT NULL LIMIT 1000',1000,2)
                    invalid=False
                    for row in sample:
                        try:
                            if not re.match(r'^\d{4}-\d{2}-\d{2}(?:$|[T ])',str(row['value'])):
                                raise ValueError('Non-lexically sortable date format')
                            datetime.fromisoformat(str(row['value']).replace('Z','+00:00'))
                        except ValueError:
                            invalid=True
                            break
                    if invalid:
                        return clarify(f'{table}.{column} contains mixed or invalid date formats. Confirm the date interpretation or normalize the field before filtering by calendar dates.')
        if (sql is None or self.settings.prefer_model_sql and plan.composition) and await self.ollama.available():
            planned = sql, source
            source = "ollama"
            try:
                sql = await self.ollama.generate_sql(asked, plan, catalog.prompt_context(plan.relevant_tables or None))
            except ModelReplyError as exc:
                sql, source = planned
                if sql is None:
                    return await run_in_threadpool(clarify, f"{exc}. Try again, or name the table, the measure and any grouping.", True)
        if sql is None:
            return await run_in_threadpool(clarify, "I could not map that question to a safe query, and the local model is unavailable. Name the table, the measure and any grouping.", True)
        correction_attempts = 0
        schema_context = catalog.prompt_context(plan.relevant_tables or None)
        while True:
            try:
                validated = validate_sql(sql, catalog)
                if plan.composition:
                    validate_coverage(plan.composition,validated)
                shown, applied, skipped = await run_in_threadpool(self._scope, validated, catalog, request.apply_filters)
                columns, rows, truncated = await run_in_threadpool(
                    self.adapter.execute_readonly, shown, self.settings.max_result_rows, self.settings.query_timeout_seconds
                )
                break
            except CoverageError as exc:
                return clarify(f'I withheld this query because an analytical operation was not preserved: {exc}')
            except (UnsafeQueryError, sqlite3.Error) as exc:
                if source != "ollama" or correction_attempts >= 2:
                    raise
                correction_attempts += 1
                try:
                    sql = await self.ollama.correct_sql(
                        asked, plan, schema_context, sql, str(exc)
                    )
                except ModelReplyError as reply:
                    return await run_in_threadpool(clarify, f"{reply}. Try again, or name the table, the measure and any grouping.", True)
        duration = (time.perf_counter() - started) * 1000
        explanation = f"Returned {len(rows)} row{'s' if len(rows) != 1 else ''} from a validated, read-only query."
        interpretations = [*interpretations, *[d for p in parts for d in date_readings(p, catalog)]]
        interpretations = [i for n, i in enumerate(interpretations) if i not in interpretations[:n]]
        if skipped:
            explanation += f" Your saved filter on {' and '.join(skipped)} was not applied, because the question is about it."
        if not rows or len(rows) == 1 and all(v in (None, 0) for v in rows[0].values()):
            explanation = ' '.join(filter(None, [explanation, await run_in_threadpool(self._span, validated, catalog)]))
        if plan.composition and plan.composition.ranking:
            explanation = ' '.join(filter(None, [explanation, await run_in_threadpool(tie_note, plan.composition, Scoped(self, catalog, request.apply_filters), rows, columns)]))
        return QueryResponse(
            question=request.question, plan=plan, sql=shown, columns=columns, rows=rows,
            metadata=QueryMetadata(source=source, duration_ms=round(duration, 2), row_count=len(rows), truncated=truncated,
                                   model=self.settings.ollama_model if source == "ollama" else None,
                                   correction_attempts=correction_attempts),
            explanation=explanation, interpretations=interpretations, filters_applied=applied,
            labels={**headings(plan.composition), **labels}, composite=bool(parts and len(parts) > 1 or labels),
        )

    def _scope(self, sql, catalog, wanted):
        """The query with the workspace's saved row filters, and what they leave out."""
        try:
            saved = self.context.load(self.adapter.path, catalog)
        except ContextError:
            return sql, [], []
        if not wanted or saved.stale or not any(m.filters for m in saved.mappings):
            return sql, [], []
        return MappedAdapter(self.adapter.path, saved.mappings).scope(sql)

    def _years(self, sql, months, catalog):
        years = set()
        numbers = ', '.join(f"'{MONTHS[m[1].casefold()]:02d}'" for m in months)
        for table, column in everyday.dated_columns(sql, catalog):
            name = quoted(column)
            rows = self.adapter.execute_readonly(f"SELECT DISTINCT STRFTIME('%Y', {name}) AS y FROM {quoted(table)} WHERE STRFTIME('%m', {name}) IN ({numbers}) AND DATE({name}) <= DATE('now', '+1 year')", 200, 8)[1]
            years |= {r['y'] for r in rows}
        return sorted(years)

    def _span(self, sql, catalog):
        """What dates there are, for a question that found nothing."""
        notes = []
        for table, column in everyday.dated_columns(sql, catalog)[:2]:
            name = quoted(column)
            row = self.adapter.execute_readonly(f'SELECT MIN(DATE({name})) AS first, MAX(DATE({name})) AS last FROM {quoted(table)}', 1, 8)[1][0]
            if row['first']:
                notes.append(f"{table}.{column} runs from {row['first']} to {row['last']}.")
        return ' '.join(notes)


class Scoped:
    """Runs follow-up queries on the same rows as the answer."""
    def __init__(self, service, catalog, wanted):
        self.service, self.catalog, self.wanted = service, catalog, wanted

    def execute_readonly(self, sql, *limits):
        return self.service.adapter.execute_readonly(self.service._scope(sql, self.catalog, self.wanted)[0], *limits)


def headings(plan):
    """Readable column headings for the generic names used in the SQL."""
    if plan is None:
        return {}
    names = {}
    for i, group in enumerate(plan.groupings):
        label = group.grain or phrase(group.field.table if is_identifier(group.field.column) and not catalog_like(group.field.column) else group.field.column)
        names['dimension' if i == 0 else f'dimension_{i + 1}'] = label.capitalize()
    if plan.measure:
        measure = plan.measure
        thing = phrase(measure.field.column) if measure.field else phrase(plan.entity)
        alias = 'record_count' if measure.function == 'count' else f'{measure.function}_{measure.field.column}'
        names[alias] = {'count': f"Different {thing.removesuffix(' id')}s" if measure.distinct else f'Number of {thing}', 'sum': f'Total {thing}', 'average': f'Average {thing}',
            'max': f'Highest {thing}', 'min': f'Lowest {thing}'}[measure.function]
    return names


def catalog_like(column):
    return len(column) > 2

