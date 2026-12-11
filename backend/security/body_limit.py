"""Bound HTTP request buffering, including requests without Content-Length."""
from uuid import uuid4
from starlette.responses import JSONResponse

class BodyLimit:
    def __init__(self, app, max_bytes=262144):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] in ('GET','HEAD','OPTIONS'):
            return await self.app(scope, receive, send)
        async def reject():
            rid = str(uuid4())
            await JSONResponse({'error': {'code':'body_too_large','message':'Request rejected'}, 'request_id':rid}, status_code=413, headers={'X-Request-ID':rid,'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'})(scope, receive, send)
        for key, value in scope.get('headers', []):
            if key == b'content-length':
                try:
                    if int(value) > self.max_bytes: return await reject()
                except ValueError:
                    return await reject()
        body = bytearray()
        while True:
            msg = await receive()
            if msg['type'] == 'http.disconnect': return
            chunk = msg.get('body', b'')
            if len(body) + len(chunk) > self.max_bytes: return await reject()
            body.extend(chunk)
            if not msg.get('more_body', False): break
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {'type':'http.request','body':bytes(body),'more_body':False}
            return await receive()
        await self.app(scope, replay, send)
