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
        try:
            digest=self.digest(token); actor,sid=uid(actor),uid(sid)
        except NetworkError:
            self.tracker.audit('ticket_redeem','invalid_ticket',actor=actor,session=sid); raise
        reason=None
        with self.tracker.tx() as c:
            r=c.execute('SELECT s.*,t.expires,t.used FROM tickets t JOIN sessions s USING(session_id) WHERE t.digest=?',(digest,)).fetchone()
            if not r: reason='unknown_ticket'
            elif r['owner_id']!=actor: reason='wrong_owner'
            elif r['session_id']!=sid or r['method']!=method: reason='wrong_scope'
            elif r['used']: reason='replayed_ticket'
            elif self.tracker.clock()>=r['expires']: reason='expired_ticket'
            elif r['state']!='issued': reason='invalid_state'
            else:
                c.execute('UPDATE tickets SET used=1 WHERE digest=?',(digest,)); c.execute("UPDATE sessions SET state='connecting' WHERE session_id=?",(sid,)); self.tracker.event(c,self.tracker.row(c,sid),'ticket_redeemed'); return self.tracker.public(self.tracker.row(c,sid))
        self.tracker.audit('ticket_redeem',reason,actor=actor,session=sid)
        raise NetworkError('INVALID_TICKET','Ticket unavailable')
