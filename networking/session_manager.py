"""Authorization boundary: identity and endpoint inventory are injected by trusted services."""
from dataclasses import dataclass, replace
from typing import Protocol
from .network_manager import NetworkError, uid
from .connection_ticket_manager import ConnectionTicketManager

@dataclass(frozen=True)
class Guest:
    vm_id: str
    owner_id: str
    state: str
    methods: frozenset[str]
    ssh_ip: str | None=None
    ssh_subnet: str | None=None
    ssh_username: str | None=None
    ssh_host_key: str | None=None
    vnc_port: int | None=None

class IdentityInventory(Protocol):
    def account_active(self,actor_id: str) -> bool: ...
    def guest(self,vm_id: str) -> Guest | None: ...
    def permitted(self,actor_id: str,vm_id: str,method: str) -> bool: ...

class SessionManager:
    def __init__(self,tracker,provider,*,mode,ttl=30):
        if mode not in ('mock','real') or (mode=='real' and getattr(provider,'simulated',True)):
            raise NetworkError('MOCK_DISABLED','Trusted live provider required')
        self.tracker=tracker; self.tracker.simulated=mode=='mock'; self.provider=provider; self.mode=mode; self.tickets=ConnectionTicketManager(tracker,ttl)
    def authorize(self,actor,vm,method):
        actor,vm=uid(actor),uid(vm)
        if method not in ('ssh','vnc'): raise NetworkError('INVALID_METHOD','Unsupported method')
        if self.provider.account_active(actor) is not True: raise NetworkError('ACCOUNT_DISABLED','Account inactive')
        g=self.provider.guest(vm)
        if not g or g.vm_id!=vm or g.owner_id!=actor or method not in g.methods or self.provider.permitted(actor,vm,method) is not True: raise NetworkError('FORBIDDEN','Console unavailable')
        if g.state not in ({'running'} if method=='ssh' else {'running','creating','paused'}): raise NetworkError('INVALID_STATE','Guest unavailable')
        return g
    def create(self,actor,vm,method):
        try:
            self.authorize(actor,vm,method); return self.tickets.issue(actor,vm,method)
        except NetworkError as exc:
            self.tracker.audit('ticket_issue',exc.code,actor=actor,resource=vm); raise
    def connect(self,actor,sid,method,ticket):
        row=self.tickets.redeem(ticket,actor,sid,method)
        try: return self.authorize(actor,row['vm_id'],method)
        except NetworkError as exc:
            self.tracker.audit('connection_authorize',exc.code,actor=actor,resource=row['vm_id'],session=sid)
            self.tracker.close(sid,'authorization_denied'); raise
        except Exception:
            self.tracker.close(sid,'authorization_denied'); raise
    def same_endpoint(self,actor,guest,method):
        current=self.authorize(actor,guest.vm_id,method)
        return replace(current,state=guest.state)==guest
    def check(self,actor,sid,guest,method):
        row=self.tracker.get(sid)
        if row['state']!='connected' or row['owner_id']!=actor or row['vm_id']!=guest.vm_id or row['method']!=method: return False
        try:
            # Any endpoint/key/owner change closes the existing connection.
            if not self.same_endpoint(actor,guest,method): return False
        except Exception: return False
        return self.tracker.touch(sid)
    def terminate(self,actor,sid):
        try:
            if self.tracker.get(sid)['owner_id']!=uid(actor): raise NetworkError('FORBIDDEN','Session unavailable')
            return self.tracker.close(sid,'user_terminated')
        except NetworkError as exc:
            self.tracker.audit('session_terminate',exc.code,actor=actor,session=sid); raise
    def list(self,actor): return self.tracker.list(actor)
    def revoke_user_sessions(self,actor): return self.tracker.revoke('owner_id',actor,'account_revoked')
    def revoke_vm_sessions(self,vm): return self.tracker.revoke('vm_id',vm,'vm_revoked')
