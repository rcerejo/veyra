"""A gateway credential protects a single private workspace, not individual users."""
import asyncio
import hmac
import logging
import time
import uuid
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.config import get_settings

# Beyond this, waiting only adds load, so callers are told to retry at once.
MAX_WAITING=64
logger=logging.getLogger('veyra.requests')


def trusted_origin(headers,settings):
    """Browsers attach Origin to every cross-site write, and pages cannot forge it.

    Clients without one (scripts, the gateway's health checks) are not browser pages,
    so they carry no cross-site risk. CORS alone does not stop a write: it only hides
    the response from the calling page.
    """
    origin=headers.get(b'origin')
    if origin is None:
        return headers.get(b'sec-fetch-site',b'none') in (b'none',b'same-origin')
    origin=origin.decode('latin-1')
    if origin in settings.cors_origins:
        return True
    host=headers.get(b'host',b'').decode('latin-1')
    return bool(host) and urlsplit(origin).netloc.casefold()==host.casefold()


class RequestBoundary:
    def __init__(self,app):
        self.app=app
        self.limit=None
        self.waiting=0

    async def __call__(self,scope,receive,send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        settings=get_settings()
        request_id=uuid.uuid4().hex
        scope.setdefault('state',{})['request_id']=request_id
        started=time.monotonic()
        headers=dict(scope['headers'])
        path=scope.get('path','')
        is_api=path.startswith('/api/')
        async def reject(status,detail,retry=False):
            logger.info('request_id=%s method=%s status=%d duration_ms=%.2f',request_id,scope.get('method'),status,(time.monotonic()-started)*1000)
            response_headers={'X-Request-ID':request_id,'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}
            if retry:
                response_headers['Retry-After']='2'
            return await JSONResponse({'detail':detail},status_code=status,headers=response_headers)(scope,receive,send)
        if is_api and (settings.environment=='production' or settings.gateway_api_key):
            supplied=headers.get(b'x-veyra-key',b'')
            expected=settings.gateway_api_key.get_secret_value().encode() if settings.gateway_api_key else b''
            if not expected or not hmac.compare_digest(supplied,expected):
                return await reject(401,'Authentication required')
        if is_api and scope.get('method') not in ('GET','HEAD','OPTIONS') and not trusted_origin(headers,settings):
            return await reject(403,'Requests from other websites are not allowed')
        if settings.environment=='production' and not settings.enable_admin_jobs and path in ('/api/evaluation','/api/prediction'):
            return await reject(403,'Administrative analysis jobs are disabled')
        if self.limit is None:
            self.limit=asyncio.Semaphore(settings.max_concurrent_requests)
        acquired=False
        if is_api:
            # A page opens several requests at once, so extras take turns rather than fail.
            if self.waiting>=MAX_WAITING:
                return await reject(503,'Server is busy; retry later',retry=True)
            self.waiting+=1
            try:
                await asyncio.wait_for(self.limit.acquire(),timeout=max(settings.queue_timeout_seconds,.01))
                acquired=True
            except TimeoutError:
                return await reject(503,'Server is busy; retry later',retry=True)
            finally:
                self.waiting-=1
        status=500
        consumed=0
        body_limit=100*1024*1024 if path in ('/api/databases/upload','/api/databases/import') else 1024*1024
        async def bounded_receive():
            nonlocal consumed
            message=await receive()
            if message['type']=='http.request':
                consumed+=len(message.get('body',b''))
                if consumed>body_limit:
                    raise HTTPException(status_code=413,detail='Request body exceeds the limit')
            return message
        async def secured_send(message):
            nonlocal status
            if message['type']=='http.response.start':
                status=message['status']
                message['headers'] = list(message.get('headers',[]))+[(b'x-request-id',request_id.encode()),(b'x-content-type-options',b'nosniff'),(b'cache-control',b'no-store')]
            await send(message)
        try:
            await self.app(scope,bounded_receive,secured_send)
        finally:
            if acquired:
                self.limit.release()
            logger.info('request_id=%s method=%s status=%d duration_ms=%.2f',request_id,scope.get('method'),status,(time.monotonic()-started)*1000)
