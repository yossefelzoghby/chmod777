"""Single-gateway durable standalone session ledger; never stores console data."""
import sqlite3, time, json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from .network_manager import NetworkError, uid


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat() if t is not None else None


class SessionTracker:
    def __init__(self, db_path, *, clock=time.time, idle_timeout=300, heartbeat_timeout=15, max_duration=3600, max_per_user=3):
        if str(db_path)==':memory:' or min(idle_timeout,heartbeat_timeout,max_duration,max_per_user)<=0:
            raise ValueError('Durable database and positive limits required')
        self.path=str(db_path); self.clock=clock; self.simulated=True
        self.idle=idle_timeout; self.heartbeat_timeout=heartbeat_timeout; self.maximum=max_duration; self.limit=max_per_user
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS sessions(session_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, vm_id TEXT NOT NULL, method TEXT NOT NULL, state TEXT NOT NULL, issued REAL NOT NULL, connected REAL, heartbeat REAL, activity REAL, disconnected REAL, reason TEXT, estimated INTEGER NOT NULL DEFAULT 0)''')
            c.execute('''CREATE TABLE IF NOT EXISTS tickets(digest TEXT PRIMARY KEY, session_id TEXT UNIQUE NOT NULL REFERENCES sessions(session_id), expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)''')
            c.execute('''CREATE TABLE IF NOT EXISTS session_events(event_id TEXT PRIMARY KEY, payload TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0)''')
            c.execute('CREATE TABLE IF NOT EXISTS security_audit(event_id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            c.execute('CREATE INDEX IF NOT EXISTS sessions_owner ON sessions(owner_id,state)')
            c.execute('CREATE INDEX IF NOT EXISTS sessions_vm ON sessions(vm_id,state)')
    @contextmanager
    def tx(self):
        c=sqlite3.connect(self.path,timeout=10,isolation_level=None); c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA foreign_keys=ON'); c.execute('BEGIN IMMEDIATE'); yield c; c.commit()
        except BaseException:
            c.rollback(); raise
        finally: c.close()
    def row(self,c,sid):
        r=c.execute('SELECT * FROM sessions WHERE session_id=?',(uid(sid),)).fetchone()
        if not r: raise NetworkError('NOT_FOUND','Session unavailable')
        return r
    def public(self,r):
        end=r['disconnected'] if r['disconnected'] is not None else self.clock()
        return dict(session_id=r['session_id'], owner_id=r['owner_id'], vm_id=r['vm_id'], method=r['method'], state=r['state'], connected_at=iso(r['connected']), last_heartbeat_at=iso(r['heartbeat']), last_activity_at=iso(r['activity']), disconnected_at=iso(r['disconnected']), duration_seconds=max(0,int(end-r['connected'])) if r['connected'] is not None else 0, termination_reason=r['reason'], estimated_end=bool(r['estimated']))
    def event(self,c,r,kind):
        event_id=str(uuid4()); p=self.public(r)
        payload=dict(event_id=event_id,owner_id=p['owner_id'],resource_id=p['vm_id'],resource_type='vm',event_type=kind,occurred_at=iso(self.clock()),session=p, billable=False,source='console_gateway_standalone',simulated=self.simulated,state_after=p['state'])
        c.execute('INSERT INTO session_events(event_id,payload) VALUES (?,?)',(event_id,json.dumps(payload)))
    def audit(self,operation,reason,*,actor=None,resource=None,session=None,result='denied'):
        # All callers use fixed operation/reason labels, not exception messages or input strings.
        def safe_id(value):
            try: return uid(value) if value is not None else None
            except NetworkError: return None
        event_id=str(uuid4())
        payload=dict(event_id=event_id,operation=operation,reason=reason,result=result,
                     actor_id=safe_id(actor),resource_id=safe_id(resource),session_id=safe_id(session),
                     occurred_at=iso(self.clock()),simulated=self.simulated)
        with self.tx() as c: c.execute('INSERT INTO security_audit VALUES (?,?)',(event_id,json.dumps(payload)))
    def audit_events(self):
        # Internal operator only; do not expose to tenant HTTP routes.
        with self.tx() as c: return [json.loads(r[0]) for r in c.execute('SELECT payload FROM security_audit ORDER BY rowid')]
    def page(self,owner,limit=50,offset=0):
        if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=100000:
            raise NetworkError('INVALID_INPUT','Invalid pagination')
        with self.tx() as c:
            return [self.public(r) for r in c.execute('SELECT * FROM sessions WHERE owner_id=? ORDER BY issued DESC,session_id LIMIT ? OFFSET ?',(uid(owner),limit,offset))]
    def get(self,sid):
        with self.tx() as c: return self.public(self.row(c,sid))
    def list(self,owner):
        with self.tx() as c: return [self.public(r) for r in c.execute('SELECT * FROM sessions WHERE owner_id=? ORDER BY issued',(uid(owner),))]
    def connected(self,sid):
        with self.tx() as c:
            r=self.row(c,sid)
            if r['state']!='connecting' or self.clock()>=c.execute('SELECT expires FROM tickets WHERE session_id=?',(sid,)).fetchone()[0]: raise NetworkError('INVALID_STATE','Session not connecting or expired')
            now=self.clock(); c.execute("UPDATE sessions SET state='connected',connected=?,heartbeat=?,activity=? WHERE session_id=?",(now,now,now,sid)); self.event(c,self.row(c,sid),'console_connected')
    def touch(self,sid,*,activity=False):
        with self.tx() as c:
            r=self.row(c,sid)
            if r['state']!='connected': return False
            now=self.clock()
            if now-r['heartbeat']>=self.heartbeat_timeout or now-r['activity']>=self.idle or now-r['connected']>=self.maximum: return False
            c.execute('UPDATE sessions SET heartbeat=?,activity=? WHERE session_id=?',(now,now if activity else r['activity'],sid)); return True
    def _end(self,c,r,reason,estimated=False):
        if r['state']=='closed': return False
        now=self.clock(); end=r['heartbeat'] if estimated and r['heartbeat'] is not None else now
        if r['connected'] is not None: end=max(end,r['connected'])
        c.execute("UPDATE sessions SET state='closed',disconnected=?,reason=?,estimated=? WHERE session_id=?",(end,reason,int(estimated),r['session_id'])); self.event(c,self.row(c,r['session_id']),'console_closed'); return True
    def close(self,sid,reason,estimated=False):
        with self.tx() as c: return self._end(c,self.row(c,sid),reason,estimated)
    def revoke(self,field,value,reason):
        if field not in ('owner_id','vm_id'): raise ValueError('Invalid selector')
        with self.tx() as c: return sum(self._end(c,r,reason) for r in c.execute(f"SELECT * FROM sessions WHERE {field}=? AND state!='closed'",(uid(value),)).fetchall())
    def sweep(self,*,restart=False):
        with self.tx() as c:
            now=self.clock(); count=0
            for r in c.execute("SELECT s.*,t.expires FROM sessions s JOIN tickets t USING(session_id) WHERE s.state!='closed'").fetchall():
                reason=None; estimated=False
                if restart: reason='gateway_restart'; estimated=r['connected'] is not None
                elif r['state'] in ('issued','connecting') and now>=r['expires']: reason='ticket_or_connect_timeout'
                elif r['state']=='connected':
                    if now-r['heartbeat']>=self.heartbeat_timeout: reason='heartbeat_timeout'; estimated=True
                    elif now-r['activity']>=self.idle: reason='idle_timeout'
                    elif now-r['connected']>=self.maximum: reason='maximum_duration'
                if reason: count+=self._end(c,r,reason,estimated)
            return count
    def total_seconds(self,owner):
        return sum(s['duration_seconds'] for s in self.list(owner))
    def pending_events(self,limit=100):
        with self.tx() as c: return [json.loads(r[0]) for r in c.execute('SELECT payload FROM session_events WHERE acknowledged=0 ORDER BY rowid LIMIT ?', (max(1,min(limit,1000)),))]
    def acknowledge_event(self,event_id):
        with self.tx() as c: c.execute('UPDATE session_events SET acknowledged=1 WHERE event_id=?',(uid(event_id),))
