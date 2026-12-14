"""Opaque, single-use ticket; atomic redemption and ownership binding."""
import hashlib, secrets
from uuid import uuid4
from .network_manager import NetworkError, uid

class ConnectionTicketManager:
    def __init__(self,tracker,ttl=30):
        if not 1<=ttl<=60: raise ValueError('TTL must be 1-60 seconds')
        self.tracker=tracker; self.ttl=ttl
    @staticmethod
    def digest(token):
        if not isinstance(token,str) or len(token)!=43: raise NetworkError('INVALID_TICKET','Ticket unavailable')
        return hashlib.sha256(token.encode()).hexdigest()
    def issue(self,actor,vm_id,method):
        if method not in ('ssh','vnc'): raise NetworkError('INVALID_METHOD','Unsupported method')
        actor,vm_id=uid(actor),uid(vm_id); self.tracker.sweep(); token=secrets.token_urlsafe(32); sid=str(uuid4()); now=self.tracker.clock()
        with self.tracker.tx() as c:
            if c.execute("SELECT count(*) FROM sessions WHERE owner_id=? AND state!='closed'",(actor,)).fetchone()[0]>=self.tracker.limit: raise NetworkError('LIMIT','Session limit reached')
            c.execute("INSERT INTO sessions(session_id,owner_id,vm_id,method,state,issued) VALUES (?,?,?,?,'issued',?)",(sid,actor,vm_id,method,now))
            c.execute('INSERT INTO tickets(digest,session_id,expires) VALUES (?,?,?)',(self.digest(token),sid,now+self.ttl)); self.tracker.event(c,self.tracker.row(c,sid),'ticket_issued')
        return {'ticket':token,'session_id':sid,'expires_in':self.ttl}
    def redeem(self,token,actor,sid,method):
        digest=self.digest(token); actor,sid=uid(actor),uid(sid)
        with self.tracker.tx() as c:
            r=c.execute('SELECT s.*,t.expires,t.used FROM tickets t JOIN sessions s USING(session_id) WHERE t.digest=?',(digest,)).fetchone()
            if not r or r['owner_id']!=actor or r['session_id']!=sid or r['method']!=method or r['used'] or r['state']!='issued' or self.tracker.clock()>=r['expires']:
                raise NetworkError('INVALID_TICKET','Ticket unavailable')
            c.execute('UPDATE tickets SET used=1 WHERE digest=?',(digest,)); c.execute("UPDATE sessions SET state='connecting' WHERE session_id=?",(sid,)); self.tracker.event(c,self.tracker.row(c,sid),'ticket_redeemed'); return self.tracker.public(self.tracker.row(c,sid))
