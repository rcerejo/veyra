from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
import logging
from pathlib import Path
import sqlite3
import traceback

from app.api.routes import router
from app.core.config import get_settings
from app.core.security import RequestBoundary
from app.database.registry import DatabaseRegistry
from app.query_engine.context import ContextError
from app.database.sqlite import SQLiteAdapter, QueryTimeoutError

settings=get_settings()
application_logger=logging.getLogger('veyra')
if not application_logger.handlers:
    handler=logging.StreamHandler()
    handler.setFormatter(logging.Formatter('%(asctime)s level=%(levelname)s logger=%(name)s %(message)s'))
    application_logger.addHandler(handler)
application_logger.setLevel(logging.INFO)
application_logger.propagate=False
app = FastAPI(title="VEYRA API", version="0.1.0", description="Local-first product intelligence",docs_url=None if settings.environment=='production' else '/docs',redoc_url=None if settings.environment=='production' else '/redoc',openapi_url=None if settings.environment=='production' else '/openapi.json')
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type","X-Veyra-Key"],
)
app.add_middleware(RequestBoundary)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=settings.allowed_hosts)
app.include_router(router)


@app.get('/livez')
def livez():
    return {'status':'ok'}


@app.get('/readyz')
def readyz():
    try:
        path=DatabaseRegistry(get_settings().database_path).active_path()
        SQLiteAdapter(path).execute_readonly('SELECT 1 FROM sqlite_master LIMIT 1',1,1)
        return {'status':'ready'}
    except (OSError,sqlite3.Error,QueryTimeoutError):
        return JSONResponse({'status':'not_ready'},status_code=503)


def _failure(request,status,detail):
    logging.getLogger('veyra.errors').warning('request_id=%s status=%d',getattr(request.state,'request_id','unavailable'),status)
    return JSONResponse({'detail':detail},status_code=status)


@app.exception_handler(QueryTimeoutError)
async def too_slow(request,exc):
    return _failure(request,408,'This took longer than the time limit. Try a shorter period or a smaller table.')


@app.exception_handler(sqlite3.Error)
async def database_error(request,exc):
    if 'interrupted' in str(exc):
        return await too_slow(request,exc)
    return _failure(request,422,f'The database could not answer this: {exc}')


@app.exception_handler(ContextError)
async def context_error(request,exc):
    return _failure(request,422,str(exc))


@app.exception_handler(FileNotFoundError)
async def database_missing(request,exc):
    return _failure(request,503,'The connected database file is missing. Choose another one in Settings.')


def error_location(exc):
    """Where it failed, without the message or values, which may contain data."""
    frames=traceback.extract_tb(exc.__traceback__)
    return ' < '.join(f'{Path(f.filename).name}:{f.lineno}:{f.name}' for f in reversed(frames[-4:])) or 'unknown'


@app.exception_handler(Exception)
async def unexpected_error(request,exc):
    request_id=getattr(request.state,'request_id','unavailable')
    logging.getLogger('veyra.errors').error('request_id=%s unhandled_error_type=%s at=%s',request_id,type(exc).__name__,error_location(exc))
    return JSONResponse({'detail':'An unexpected server error occurred'},status_code=500,headers={'X-Request-ID':request_id,'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

