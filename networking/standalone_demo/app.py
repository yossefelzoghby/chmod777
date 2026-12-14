"""Loopback-only mock echo demo. Launch via python -m networking.standalone_demo.app."""
import asyncio, secrets, tempfile
from pathlib import Path
from ..gateway_api import create_app
from ..session_manager import Guest, SessionManager
from ..session_tracker import SessionTracker

A='11111111-1111-4111-8111-111111111111'
B='22222222-2222-4222-8222-222222222222'
VA='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
VB='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
class MockProvider:
    simulated=True
    def __init__(self):
        self.accounts={A:True,B:True}; self.guests={VA:Guest(VA,A,'running',frozenset(('ssh','vnc'))),VB:Guest(VB,B,'running',frozenset(('ssh','vnc')))}
    def account_active(self,a): return self.accounts.get(a,False)
    def guest(self,v): return self.guests.get(v)
    def permitted(self,a,v,m): return True
class Echo:
    def __init__(self): self.queue=asyncio.Queue(); self.size=(80,24); self.closed=False
    async def write(self,data): await self.queue.put(data)
    async def read(self): return await self.queue.get()
    async def resize(self,cols,rows): self.size=(cols,rows)
    async def close(self): self.closed=True
async def echo_factory(g,m): return Echo()

def main():
    import uvicorn
    with tempfile.TemporaryDirectory() as d:
        token=secrets.token_urlsafe(32)
        provider=MockProvider(); manager=SessionManager(SessionTracker(Path(d)/'demo.db'),provider,mode='mock')
        def authenticate(scope):
            value=scope.headers.get('authorization','')
            return A if secrets.compare_digest(value,'Bearer '+token) else None
        app=create_app(manager,authenticate,allowed_origins={'http://127.0.0.1:8765'},transport_factory=echo_factory,allow_insecure_mock=True)
        print('LOCAL MOCK ONLY — echo bytes, no shell and no VNC display')
        print('Temporary demo bearer (not a real credential):',token)
        print('VM ID:',VA)
        uvicorn.run(app,host='127.0.0.1',port=8765,workers=1,access_log=False,ws_max_size=65536)
if __name__=='__main__': main()
