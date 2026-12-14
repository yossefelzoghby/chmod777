"""Standalone ASGI adapter. Backend supplies authenticated identity; no browser actor header."""
import asyncio, json
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Request, WebSocket
from anyio import CancelScope
from fastapi.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect
from .network_manager import NetworkError, uid
from .ssh_gateway import open_ssh
from .vnc_gateway import open_vnc


def create_app(manager, authenticate, *, allowed_origins, transport_factory=None, key_provider=None, allow_insecure_mock=False, poll=1.0, csrf_validator=None):
    if not allowed_origins or '*' in allowed_origins or not 0<poll<=2: raise ValueError('Exact allowed origins and bounded polling required')
    if manager.mode=='real' and not callable(csrf_validator): raise ValueError('Trusted CSRF validator required')
    if manager.mode=='real' and (allow_insecure_mock or transport_factory is not None): raise ValueError('Mock transport cannot run in real mode')
    if manager.mode=='mock' and transport_factory is None: raise ValueError('Mock mode requires explicit fake transport')
    async def factory(guest,method):
        if transport_factory: return await transport_factory(guest,method)
        if method=='ssh': return await open_ssh(guest,key_provider)
        return await open_vnc(guest)
    @asynccontextmanager
    async def lifespan(app):
        manager.tracker.sweep(restart=True)
        async def cleanup():
            while True:
                await asyncio.sleep(poll); manager.tracker.sweep()
        task=asyncio.create_task(cleanup())
        try: yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError): await task
            manager.tracker.sweep(restart=True)
    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    def actor(scope):
        a=None
        try:
            secure=scope.url.scheme in ('https','wss')
            if not secure and not (manager.mode=='mock' and allow_insecure_mock): raise NetworkError('FORBIDDEN','Secure transport required')
            origin=scope.headers.get('origin')
            websocket=scope.scope['type']=='websocket'
            safe=not websocket and scope.method in ('GET','HEAD','OPTIONS')
            if (origin is not None and origin not in allowed_origins) or (not safe and origin is None):
                manager.tracker.audit('request_authorize','origin_denied'); raise NetworkError('FORBIDDEN','Origin denied')
            a=authenticate(scope)
            if not a: raise NetworkError('FORBIDDEN','Authentication required')
            a=uid(a)
            if manager.provider.account_active(a) is not True: raise NetworkError('ACCOUNT_DISABLED','Account inactive')
            if not websocket and not safe and csrf_validator is not None and csrf_validator(scope,a) is not True:
                manager.tracker.audit('request_authorize','csrf_denied',actor=a); raise NetworkError('FORBIDDEN','CSRF denied')
            return a
        except NetworkError as exc:
            manager.tracker.audit('request_authorize',exc.code,actor=a); raise
    @app.exception_handler(NetworkError)
    async def err(request,exc):
        return JSONResponse({'error':{'code':exc.code,'message':exc.message}},status_code=403 if exc.code in ('FORBIDDEN','ACCOUNT_DISABLED','INVALID_TICKET') else 400,headers={'Cache-Control':'no-store'})
    @app.post('/api/v1/console/sessions')
    async def create(request:Request):
        a=actor(request); raw=bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk)>4096: raise NetworkError('INVALID_INPUT','Request too large')
            raw.extend(chunk)
        try: data=json.loads(raw)
        except (ValueError,UnicodeError): raise NetworkError('INVALID_INPUT','Invalid request') from None
        if not isinstance(data,dict) or set(data)!={'vm_id','method'}: raise NetworkError('INVALID_INPUT','Only VM ID and method allowed')
        return JSONResponse(manager.create(a,data['vm_id'],data['method']),headers={'Cache-Control':'no-store'})
    @app.get('/api/v1/console/sessions')
    async def listing(request:Request,limit:int=50,offset:int=0):
        return JSONResponse(manager.tracker.page(actor(request),limit,offset),headers={'Cache-Control':'no-store'})
    @app.delete('/api/v1/console/sessions/{sid}')
    async def terminate(request:Request,sid:str):
        return JSONResponse({'closed':manager.terminate(actor(request),sid)},headers={'Cache-Control':'no-store'})
    @app.websocket('/api/v1/console/connect/{method}/{sid}')
    async def connect(ws:WebSocket,method:str,sid:str):
        redeemed=False; accepted=False; transport=None; tasks=[]; reason='transport_error'; a=None
        try:
            a=actor(ws)
            protocols=ws.scope.get('subprotocols',[])
            # Ticket is in an upgrade header, not a query or reusable cookie.
            if 'binary' not in protocols or len(protocols)!=2: raise NetworkError('INVALID_TICKET','Upgrade denied')
            token=next((p[7:] for p in protocols if p.startswith('ticket.')),None)
            if token is None: raise NetworkError('INVALID_TICKET','Upgrade denied')
            g=manager.connect(a,sid,method,token); redeemed=True
            transport=await asyncio.wait_for(factory(g,method),timeout=12)
            if not manager.same_endpoint(a,g,method): raise NetworkError('FORBIDDEN','Guest changed')
            manager.tracker.sweep(); manager.tracker.connected(sid)
            await ws.accept(subprotocol='binary'); accepted=True
            async def upstream():
                while True:
                    msg=await ws.receive()
                    if msg['type']=='websocket.disconnect': return 'browser_disconnected'
                    if not manager.check(a,sid,g,method) or authenticate(ws)!=a: return 'authorization_or_timeout'
                    b=msg.get('bytes'); t=msg.get('text')
                    if b is not None and 0<len(b)<=65536:
                        if not manager.tracker.touch(sid,activity=True): return 'authorization_or_timeout'
                        await transport.write(b)
                    elif method=='ssh' and t is not None and len(t)<=128:
                        try: v=json.loads(t)
                        except ValueError: return 'invalid_message'
                        if not isinstance(v,dict) or set(v)!={'cols','rows'} or any(type(v[k]) is not int or not 1<=v[k]<=500 for k in v): return 'invalid_message'
                        if not manager.tracker.touch(sid,activity=True): return 'authorization_or_timeout'
                        await transport.resize(v['cols'],v['rows'])
                    else: return 'invalid_message'
            async def downstream():
                while True:
                    data=await transport.read()
                    if not data: return 'guest_disconnected'
                    if not manager.check(a,sid,g,method) or authenticate(ws)!=a: return 'authorization_or_timeout'
                    await ws.send_bytes(data)
            async def monitor():
                while True:
                    await asyncio.sleep(poll)
                    if authenticate(ws)!=a or not manager.check(a,sid,g,method): return 'authorization_or_timeout'
            tasks=[asyncio.create_task(fn()) for fn in (upstream,downstream,monitor)]
            done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            reason=next(iter(done)).result()
        except WebSocketDisconnect: reason='browser_disconnected'
        except NetworkError as exc:
            reason='authorization_denied'; manager.tracker.audit('websocket_connect',exc.code,actor=a,session=sid)
        except asyncio.CancelledError: reason='gateway_shutdown'
        except Exception:
            reason='transport_error'; manager.tracker.audit('websocket_connect','transport_error',actor=a,session=sid) # no credentials or terminal content in logs
        finally:
            with CancelScope(shield=True):
                for task in tasks: task.cancel()
                if tasks: await asyncio.gather(*tasks,return_exceptions=True)
                if transport:
                    with suppress(Exception): await asyncio.wait_for(transport.close(),timeout=3)
                if redeemed: manager.tracker.close(sid,reason)
                with suppress(Exception): await ws.close(code=1000 if accepted else 1008)
    return app
