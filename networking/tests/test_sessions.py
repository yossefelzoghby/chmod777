import tempfile, unittest, concurrent.futures, sqlite3
from pathlib import Path
from dataclasses import replace
from networking.network_manager import NetworkError
from networking.session_tracker import SessionTracker
from networking.session_manager import SessionManager
from networking.standalone_demo.app import MockProvider,A,B,VA,VB,Echo
from networking.ssh_gateway import validate_ssh
from networking.vnc_gateway import open_vnc
from networking.gateway_api import create_app
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import asyncio

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.now=1000
        self.path=Path(self.tmp.name)/'sessions.db'; self.t=SessionTracker(self.path,clock=lambda:self.now,idle_timeout=30,heartbeat_timeout=10,max_duration=100,max_per_user=4)
        self.p=MockProvider(); self.m=SessionManager(self.t,self.p,mode='mock',ttl=20)
    def issue(self,method='ssh'): return self.m.create(A,VA,method)
    def redeem(self,x,method='ssh'): return self.m.connect(A,x['session_id'],method,x['ticket'])
    def active(self):
        x=self.issue(); self.redeem(x); self.t.connected(x['session_id']); return x['session_id']
    def test_wrong_owner(self):
        with self.assertRaises(NetworkError): self.m.create(B,VA,'ssh')
    def test_disabled(self):
        self.p.accounts[A]=False
        with self.assertRaises(NetworkError): self.issue()
    def test_invalid_method(self):
        with self.assertRaises(NetworkError): self.issue('rdp')
    def test_mock_disabled(self):
        with self.assertRaises(NetworkError): SessionManager(self.t,self.p,mode='real')
    def test_wrong_scope(self):
        x=self.issue()
        for a,s,m in [(B,x['session_id'],'ssh'),(A,x['session_id'],'vnc'),(A,VB,'ssh')]:
            with self.assertRaises(NetworkError): self.m.connect(a,s,m,x['ticket'])
        self.redeem(x)
    def test_replay_concurrent(self):
        x=self.issue()
        def run(_):
            try: self.redeem(x); return True
            except NetworkError: return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: self.assertEqual(sum(pool.map(run,range(8))),1)
    def test_ticket_not_persisted(self):
        x=self.issue(); self.assertNotIn(x['ticket'].encode(),self.path.read_bytes())
    def test_expired(self):
        x=self.issue(); self.now+=20
        with self.assertRaises(NetworkError): self.redeem(x)
        self.assertEqual(self.t.sweep(),1)
    def test_disabled_after_ticket(self):
        x=self.issue(); self.p.accounts[A]=False
        with self.assertRaises(NetworkError): self.redeem(x)
        self.assertEqual(self.t.get(x['session_id'])['state'],'closed')
    def test_connect_timeout(self):
        x=self.issue(); self.redeem(x); self.now+=20
        with self.assertRaises(NetworkError): self.t.connected(x['session_id'])
    def test_duration_only_after_transport(self):
        x=self.issue(); self.now+=5; self.redeem(x); self.now+=2; self.t.connected(x['session_id']); self.now+=4; self.t.close(x['session_id'],'done')
        self.assertEqual(self.t.total_seconds(A),4); self.assertEqual(self.t.total_seconds(B),0)
    def test_revocation(self):
        s=self.active(); self.assertEqual(self.m.revoke_user_sessions(A),1); self.assertFalse(self.m.check(A,s,self.p.guest(VA),'ssh'))
    def test_vm_revocation(self):
        s=self.active(); self.m.revoke_vm_sessions(VA); self.assertEqual(self.t.get(s)['termination_reason'],'vm_revoked')
    def test_disable_live(self):
        s=self.active(); self.p.accounts[A]=False; self.assertFalse(self.m.check(A,s,self.p.guest(VA),'ssh'))
    def test_state_changed(self):
        s=self.active(); g=self.p.guest(VA); self.p.guests[VA]=replace(g,state='stopped'); self.assertFalse(self.m.check(A,s,g,'ssh'))
    def test_heartbeat_and_restart(self):
        s=self.active(); self.now+=5; self.t.touch(s); self.now+=11; self.t.sweep(); row=self.t.get(s); self.assertTrue(row['estimated_end']); self.assertEqual(row['duration_seconds'],5)
        s=self.active(); self.now+=2; self.t.touch(s); self.now+=3
        restarted=SessionTracker(self.path,clock=lambda:self.now); restarted.sweep(restart=True); self.assertEqual(restarted.get(s)['duration_seconds'],2)
    def test_idle(self):
        s=self.active()
        for _ in range(5): self.now+=5; self.assertTrue(self.t.touch(s))
        self.now+=5; self.assertFalse(self.t.touch(s)); self.t.sweep(); self.assertEqual(self.t.get(s)['termination_reason'],'idle_timeout')
    def test_events(self):
        s=self.active(); self.t.close(s,'done'); self.t.close(s,'duplicate'); events=self.t.pending_events(); self.assertEqual(len(events),4); self.assertTrue(all(not e['billable'] for e in events)); self.t.acknowledge_event(events[0]['event_id']); self.assertEqual(len(self.t.pending_events()),3)
    def test_limit(self):
        for _ in range(4): self.issue()
        with self.assertRaises(NetworkError): self.issue()
    def test_vnc_boot(self):
        self.p.guests[VA]=replace(self.p.guest(VA),state='creating'); self.issue('vnc')
        with self.assertRaises(NetworkError): self.issue('ssh')
    def test_ssh_endpoint(self):
        g=replace(self.p.guest(VA),ssh_ip='10.240.1.8',ssh_subnet='10.240.1.0/24',ssh_username='guest',ssh_host_key='fixture')
        self.assertEqual(validate_ssh(g),'10.240.1.8')
        for ip in ('127.0.0.1','10.240.1.1','10.240.2.8','8.8.8.8'):
            with self.assertRaises(NetworkError): validate_ssh(replace(g,ssh_ip=ip))
    def test_vnc_invalid_port(self):
        with self.assertRaises(NetworkError): asyncio.run(open_vnc(replace(self.p.guest(VA),vnc_port=22)))

class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.p=MockProvider(); self.t=SessionTracker(Path(self.tmp.name)/'db.sqlite3'); self.m=SessionManager(self.t,self.p,mode='mock'); self.transports=[]
        async def factory(g,m):
            x=Echo(); self.transports.append(x); return x
        self.origin='http://testserver'; self.headers={'origin':self.origin,'authorization':'fixture-a'}
        app=create_app(self.m,lambda s:A if s.headers.get('authorization')=='fixture-a' else None,allowed_origins={self.origin},transport_factory=factory,allow_insecure_mock=True,poll=.05)
        self.client=TestClient(app); self.client.__enter__(); self.addCleanup(self.client.__exit__,None,None,None)
    def issue(self,method='ssh'):
        r=self.client.post('/api/v1/console/sessions',headers=self.headers,json={'vm_id':VA,'method':method}); self.assertEqual(r.status_code,200,r.text); return r.json()
    def path(self,x,method='ssh'): return '/api/v1/console/connect/'+method+'/'+x['session_id']
    def ws(self,x,method='ssh',headers=None): return self.client.websocket_connect(self.path(x,method),headers=headers or self.headers,subprotocols=['binary','ticket.'+x['ticket']])
    def test_http_reject_arbitrary_target(self):
        r=self.client.post('/api/v1/console/sessions',headers=self.headers,json={'vm_id':VA,'method':'ssh','host':'127.0.0.1'}); self.assertEqual(r.status_code,400)
    def test_unauthenticated(self):
        self.assertEqual(self.client.post('/api/v1/console/sessions',headers={'origin':self.origin},json={'vm_id':VA,'method':'ssh'}).status_code,403)
    def test_wrong_origin(self):
        x=self.issue()
        with self.assertRaises(WebSocketDisconnect):
            with self.ws(x,headers={**self.headers,'origin':'http://evil.invalid'}): pass
    def test_echo_and_resize(self):
        x=self.issue()
        with self.ws(x) as w:
            w.send_json({'cols':100,'rows':40}); w.send_bytes(b'hello'); self.assertEqual(w.receive_bytes(),b'hello'); self.assertEqual(self.transports[0].size,(100,40))
        with self.assertRaises(WebSocketDisconnect):
            with self.ws(x): pass
    def test_vnc_binary(self):
        x=self.issue('vnc')
        with self.ws(x,'vnc') as w:
            w.send_bytes(b'RFB test fixture'); self.assertEqual(w.receive_bytes(),b'RFB test fixture')
    def test_live_deactivation(self):
        x=self.issue()
        with self.ws(x) as w:
            self.p.accounts[A]=False
            with self.assertRaises(WebSocketDisconnect): w.receive_bytes()
    def test_live_revocation(self):
        x=self.issue()
        with self.ws(x) as w:
            self.m.revoke_vm_sessions(VA)
            with self.assertRaises(WebSocketDisconnect): w.receive_bytes()
    def test_invalid_resize(self):
        x=self.issue()
        with self.ws(x) as w:
            w.send_json({'cols':0,'rows':40})
            with self.assertRaises(WebSocketDisconnect): w.receive_bytes()
