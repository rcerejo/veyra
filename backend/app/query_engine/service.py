from __future__ import annotations

import time
import sqlite3
import re
from datetime import datetime
from starlette.concurrency import run_in_threadpool

from app.ai.ollama import ModelReplyError, OllamaClient
from app.core.config import Settings
from app.database.schema import SchemaCatalog
from app.database.sqlite import SQLiteAdapter
from app.database.registry import DatabaseRegistry
from app.query_engine.context import ContextStore, active_notes, date_readings, documented_matches, interpret, suggestions, unknown_words
from app.query_engine.naming import is_date_name
from app.query_engine.planner import deterministic_sql, plan_question
from app.query_engine.ranking import tie_note
from app.query_engine.semantic import _date_column
from app.query_engine.compositional import plan_compositional, validate_coverage, CoverageError
from app.query_engine.temporal import temporal_fields,validate_timestamp_column
from app.query_engine.validator import UnsafeQueryError, validate_sql
from app.schemas.query import ClarificationResponse, QueryMetadata, QueryRequest, QueryResponse


class QueryService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.adapter = SQLiteAdapter(DatabaseRegistry(settings.database_path).active_path())
        self.context = ContextStore(settings.database_path)
        self.ollama = OllamaClient(settings.ollama_url, settings.ollama_model,settings.sql_examples_path)

    async def ask(self, request: QueryRequest) -> QueryResponse | ClarificationResponse:
        if re.match(r'^\s*(delete|drop|update|insert|alter|truncate)\b',request.question,re.IGNORECASE):
            return ClarificationResponse(question=request.question,message='VEYRA supports read-only analysis. Data modification requests cannot be executed.',suggestions=[])
        started = time.perf_counter()
        def discover_catalog():
            catalog = SchemaCatalog(self.adapter.discover_schema(), self.adapter.profile_values(sample_limit=50))
            context = self.context.describe(self.adapter, catalog)
            catalog.descriptions = {(n.table, n.column): n.text for n in active_notes(context)}
            if not context.stale:
                catalog.date_defaults = {d.table: d.column for d in context.dates}
            return catalog, context
        catalog, context = await run_in_threadpool(discover_catalog)
        # Everything below plans the question in the database's own words.
        asked, interpretations = interpret(request.question, catalog, context)
        def clarify(message, suggest=False, first=()):
            plans = lambda option: plan_compositional(option, catalog).sql is not None
            rewrites, hints = documented_matches(asked, catalog, context)
            message = ' '.join([message, *hints])
            first = [*rewrites, *first]
            return ClarificationResponse(question=request.question, message=message, interpretations=interpretations,
                unknown_words=unknown_words(asked, catalog),
                suggestions=suggestions(asked, catalog, plans, first) if suggest else [])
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
        if sql is not None:
            plan = plan_question(asked)
            source = "deterministic"
        else:
            semantic = plan_compositional(asked, catalog)
            plan = semantic.plan
            sql = semantic.sql
            source = "semantic"
            if sql is None and semantic.clarification:
                return await run_in_threadpool(clarify, semantic.clarification, True, semantic.suggestions)
            if sql is not None and plan.composition and temporal_fields(plan.composition):
                try:
                    for field in temporal_fields(plan.composition):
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
        if (sql is None or self.settings.prefer_model_sql) and await self.ollama.available():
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
                columns, rows, truncated = await run_in_threadpool(
                    self.adapter.execute_readonly, validated, self.settings.max_result_rows, self.settings.query_timeout_seconds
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
        interpretations = [*interpretations, *date_readings(plan.composition, catalog)]
        if plan.composition and plan.composition.ranking:
            explanation = ' '.join(filter(None, [explanation, await run_in_threadpool(tie_note, plan.composition, self.adapter, rows, columns)]))
        return QueryResponse(
            question=request.question, plan=plan, sql=validated, columns=columns, rows=rows,
            metadata=QueryMetadata(source=source, duration_ms=round(duration, 2), row_count=len(rows), truncated=truncated,
                                   model=self.settings.ollama_model if source == "ollama" else None,
                                   correction_attempts=correction_attempts),
            explanation=explanation, interpretations=interpretations,
        )

