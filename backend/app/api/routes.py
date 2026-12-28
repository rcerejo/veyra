from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings, get_settings
from app.database.schema import SchemaCatalog
from app.database.sqlite import QueryTimeoutError, SQLiteAdapter
from app.database.registry import DatabaseRegistry, DatabaseRegistryError, MAX_DATABASE_BYTES, SQLITE_HEADER
from app.database import importer
from app.metrics.activity import ACTIVITY_DEFINITIONS, ActivityMetricService, MetricSchemaError, available_events
from app.query_engine.service import QueryService
from app.query_engine.saved import SavedQuestions
from app.query_engine.validator import UnsafeQueryError
from app.query_engine.context import ContextConflict, ContextError, ContextStore
from app.schemas.context import ContextUpdate, DatasetContext
from app.schemas.query import ClarificationResponse, QueryRequest, QueryResponse
from app.schemas.database import CombineDatabases, DatabaseInfo, DatabaseList, DatabaseSelection, ImportedFile, ImportResult, RemoveQuestion, SaveQuestion
from app.database.mapping import filter_notes, quoted
from app.database.combine import DatabaseCombiner
from app.schemas.metrics import ActivityMetrics, MetricDefinition
from app.metrics.retention import retention
from app.metrics.funnel import FunnelRequest, funnel
from app.metrics.experiments import experiments
from app.metrics.statistics import power_plan
from app.metrics.investigations import InvestigationRequest, InvestigationQuestion, investigate, investigate_question
from app.metrics.growth import growth
from app.metrics.prediction import predict
from app.metrics.evaluation import evaluate

router = APIRouter(prefix="/api")


@router.post('/investigations/ask')
def investigation_question(request: InvestigationQuestion,settings: Settings = Depends(get_settings)) -> dict:
    try:
        return investigate_question(_dashboard_adapter(settings),request.question)
    except MetricSchemaError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/evaluation')
async def evaluation(include_models: bool = False, settings: Settings = Depends(get_settings)) -> dict:
    return await evaluate(settings,include_models)


@router.post('/prediction')
def prediction(settings: Settings = Depends(get_settings)) -> dict:
    try:
        return predict(_dashboard_adapter(settings))
    except MetricSchemaError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.get('/metrics/growth')
def growth_metrics(start: date | None = None, end: date | None = None, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return growth(_dashboard_adapter(settings),start,end)
    except MetricSchemaError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/investigations')
def investigation(request: InvestigationRequest, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return investigate(_dashboard_adapter(settings), request)
    except MetricSchemaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/experiments/power')
def experiment_power(baseline: float = Query(gt=0, lt=1), effect: float = Query(gt=0, lt=1), per_arm: int = Query(ge=2), target: float = Query(default=.8, gt=.5, lt=1)) -> dict:
    try:
        return power_plan(baseline, effect, per_arm, target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/experiments")
def experiment_analysis(expected_treatment_share: float | None = Query(default=None, gt=0, lt=1), conversion_event: str = Query(default='purchase', min_length=1, max_length=100), control: str | None = Query(default=None, max_length=100), window_days: int = Query(default=7, ge=1, le=90), settings: Settings = Depends(get_settings)) -> list[dict]:
    try:
        return experiments(_dashboard_adapter(settings), expected_treatment_share, conversion_event, window_days, control)
    except MetricSchemaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/metrics/funnel")
def funnel_metrics(request: FunnelRequest, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return funnel(_dashboard_adapter(settings), request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/metrics/retention")
def retention_metrics(activation_event: str = Query(default='purchase', min_length=1, max_length=100), settings: Settings = Depends(get_settings)) -> dict:
    try:
        return retention(_dashboard_adapter(settings), activation_event)
    except MetricSchemaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _active_adapter(settings: Settings) -> SQLiteAdapter:
    return SQLiteAdapter(DatabaseRegistry(settings.database_path).active_path())


def _dashboard_adapter(settings: Settings) -> SQLiteAdapter:
    adapter = _active_adapter(settings)
    try:
        return ContextStore(settings.database_path).dashboard_adapter(adapter, SchemaCatalog(adapter.discover_schema()))
    except ContextError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/metrics/filters")
def dashboard_filters(settings: Settings = Depends(get_settings)) -> dict:
    adapter = _dashboard_adapter(settings)
    return {"filters": filter_notes(adapter.mappings.values()), "warnings": adapter.warnings}


@router.get("/values")
def column_values(table: str = Query(max_length=128), column: str = Query(max_length=128), settings: Settings = Depends(get_settings)) -> dict:
    """The distinct values of one column, to choose from. Columns with too many are declined."""
    adapter = _active_adapter(settings)
    if (table, column) not in {(t.name, c.name) for t in adapter.discover_schema() for c in t.columns}:
        raise HTTPException(status_code=422, detail="This column does not exist in the connected database.")
    name = quoted(column)
    rows = adapter.execute_readonly(f"SELECT CAST({name} AS TEXT) AS value, COUNT(*) AS rows FROM {quoted(table)} GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 51", 51, 8)[1]
    return {"values": rows[:50] if len(rows) <= 50 else [], "too_many": len(rows) > 50}


@router.get("/metrics/events")
def event_names(settings: Settings = Depends(get_settings)) -> dict:
    return {"events": available_events(_dashboard_adapter(settings))}


@router.get("/health")
async def health(settings: Settings = Depends(get_settings)) -> dict:
    service = QueryService(settings)
    active_path = DatabaseRegistry(settings.database_path).active_path()
    database_ready = active_path.is_file()
    return {
        "status": "ok" if database_ready else "degraded",
        "database": {"connected": database_ready, "name": active_path.name},
        "ollama": {"available": await service.ollama.available(), "model": settings.ollama_model},
    }


@router.get("/schema")
def schema(settings: Settings = Depends(get_settings)) -> dict:
    try:
        adapter = _active_adapter(settings)
        return SchemaCatalog(adapter.discover_schema(), adapter.profile_values()).as_dict()
    except (FileNotFoundError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/context", response_model=DatasetContext)
def read_context(settings: Settings = Depends(get_settings)) -> DatasetContext:
    try:
        adapter = _active_adapter(settings)
        return ContextStore(settings.database_path).overview(adapter, SchemaCatalog(adapter.discover_schema()))
    except ContextError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/context", response_model=DatasetContext)
def save_context(update: ContextUpdate, settings: Settings = Depends(get_settings)) -> DatasetContext:
    try:
        adapter = _active_adapter(settings)
        store, catalog = ContextStore(settings.database_path), SchemaCatalog(adapter.discover_schema())
        store.save(adapter, catalog, update)
        return store.overview(adapter, catalog)
    except ContextConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ContextError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/query", response_model=QueryResponse | ClarificationResponse)
async def query(request: QueryRequest, settings: Settings = Depends(get_settings)) -> QueryResponse | ClarificationResponse:
    try:
        return await QueryService(settings).ask(request)
    except ContextError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except UnsafeQueryError as exc:
        raise HTTPException(status_code=422, detail=f"Generated query was rejected: {exc}") from exc
    except sqlite3.Error as exc:
        raise HTTPException(status_code=422, detail=f"Query execution failed: {exc}") from exc
    except QueryTimeoutError as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc


@router.get("/questions/starters")
def starter_questions(settings: Settings = Depends(get_settings)) -> dict:
    return {"questions": QueryService(settings).starters()}


@router.get("/databases", response_model=DatabaseList)
def databases(settings: Settings = Depends(get_settings)) -> DatabaseList:
    registry = DatabaseRegistry(settings.database_path)
    return DatabaseList(databases=[DatabaseInfo(**item.__dict__) for item in registry.list()])


@router.post("/databases/activate", response_model=DatabaseInfo)
def activate_database(selection: DatabaseSelection, settings: Settings = Depends(get_settings)) -> DatabaseInfo:
    registry = DatabaseRegistry(settings.database_path)
    try:
        active = registry.activate(selection.name)
    except DatabaseRegistryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DatabaseInfo(name=active.relative_to(registry.root).as_posix(), size_bytes=active.stat().st_size, active=True)


@router.post("/databases/delete", response_model=DatabaseList)
def delete_database(selection: DatabaseSelection, settings: Settings = Depends(get_settings)) -> DatabaseList:
    try:
        path = DatabaseRegistry(settings.database_path).delete(selection.name)
        ContextStore(settings.database_path).forget(path)
    except DatabaseRegistryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="The file could not be deleted. Close other programs using it, then try again.") from exc
    return databases(settings)


@router.get('/databases/schema')
def database_source_schema(name: str = Query(min_length=1,max_length=255), settings: Settings = Depends(get_settings)) -> dict:
    try:
        return DatabaseCombiner(DatabaseRegistry(settings.database_path)).schema(name)
    except DatabaseRegistryError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/databases/combine',status_code=201)
def combine_databases(request: CombineDatabases, settings: Settings = Depends(get_settings)) -> dict:
    try:
        return DatabaseCombiner(DatabaseRegistry(settings.database_path)).create(request)
    except DatabaseRegistryError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.get('/databases/provenance')
def database_provenance(name: str = Query(min_length=1,max_length=255), settings: Settings = Depends(get_settings)) -> dict:
    try:
        return DatabaseCombiner(DatabaseRegistry(settings.database_path)).provenance(name)
    except DatabaseRegistryError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.get("/metrics/definitions", response_model=list[MetricDefinition])
def metric_definitions() -> tuple[MetricDefinition, ...]:
    return ACTIVITY_DEFINITIONS


@router.get("/metrics/activity", response_model=ActivityMetrics)
def activity_metrics(
    start: date | None = None,
    end: date | None = None,
    settings: Settings = Depends(get_settings),
) -> ActivityMetrics:
    try:
        return ActivityMetricService(_dashboard_adapter(settings), settings.query_timeout_seconds).calculate(start, end)
    except (MetricSchemaError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def _read_upload(request: Request) -> bytearray:
    # A web page can only send this type cross-site after a CORS preflight, which we refuse.
    if request.headers.get("content-type", "").split(";")[0].strip().casefold() != "application/octet-stream":
        raise HTTPException(status_code=415, detail="Upload the database as application/octet-stream")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared=int(content_length)
            if declared<0:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(status_code=400,detail='Invalid Content-Length') from exc
        if declared>MAX_DATABASE_BYTES:
            raise HTTPException(status_code=413, detail="Database exceeds the 100 MB upload limit")
    content=bytearray()
    async for chunk in request.stream():
        if len(content)+len(chunk)>MAX_DATABASE_BYTES:
            raise HTTPException(status_code=413,detail='Database exceeds the 100 MB upload limit')
        content.extend(chunk)
    return content


@router.post("/databases/import", response_model=ImportResult, status_code=201)
async def import_files(
    request: Request,
    files: str = Query(max_length=8000, description='JSON list of {"name","size"}; the body holds the files in that order'),
    replace: str | None = Query(default=None, min_length=1, max_length=255),
    settings: Settings = Depends(get_settings),
) -> ImportResult:
    """Store one SQLite file, or CSV and Excel files as one database, optionally over an older copy."""
    try:
        listed = TypeAdapter(list[ImportedFile]).validate_json(files)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="The list of files is not valid") from exc
    content = await _read_upload(request)
    if not listed or sum(f.size for f in listed) != len(content):
        raise HTTPException(status_code=422, detail="The files did not arrive complete. Try again.")
    registry = DatabaseRegistry(settings.database_path)

    def store():
        parts, start = [], 0
        for item in listed:
            parts.append((item.name, bytes(content[start:start + item.size])))
            start += item.size
        name, data, notes = parts[0][0], parts[0][1], []
        if len(parts) > 1 or not data.startswith(SQLITE_HEADER):
            data, notes = importer.build(parts)
            name = Path(name).stem + '.db' if len(parts) == 1 else 'imported.db'
        if not replace:
            return registry.upload(name, data), notes
        path = registry.replace(replace, data)
        adapter = SQLiteAdapter(path)
        kept = ContextStore(settings.database_path).carry_over(adapter, SchemaCatalog(adapter.discover_schema()))
        return path, [*notes, *([kept] if kept else [])]
    try:
        path, notes = await run_in_threadpool(store)
    except (DatabaseRegistryError, ContextError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ImportResult(notes=notes, database=DatabaseInfo(name=path.relative_to(registry.root).as_posix(), size_bytes=path.stat().st_size, active=path == registry.active_path()))


def _saved(settings: Settings) -> SavedQuestions:
    return SavedQuestions(settings.database_path, DatabaseRegistry(settings.database_path).active_path())


@router.get("/saved")
def saved_questions(settings: Settings = Depends(get_settings)) -> dict:
    return {"questions": _saved(settings).list()}


@router.post("/saved")
def save_question(item: SaveQuestion, settings: Settings = Depends(get_settings)) -> dict:
    return {"questions": _saved(settings).add(item.question, item.title)}


@router.post("/saved/delete")
def remove_question(item: RemoveQuestion, settings: Settings = Depends(get_settings)) -> dict:
    return {"questions": _saved(settings).remove(item.id)}


@router.post("/databases/upload", response_model=DatabaseInfo, status_code=201)
async def upload_database(
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    settings: Settings = Depends(get_settings),
) -> DatabaseInfo:
    content = await _read_upload(request)
    registry = DatabaseRegistry(settings.database_path)
    try:
        # Uploading never changes the shared active database; connecting is a separate step.
        path = await run_in_threadpool(registry.upload, filename, content)
    except DatabaseRegistryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DatabaseInfo(name=path.relative_to(registry.root).as_posix(), size_bytes=path.stat().st_size, active=False)
