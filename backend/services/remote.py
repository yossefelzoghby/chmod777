from sqlalchemy import select, or_, and_
from backend.database.models import RemoteSession, now

IDLE_SECONDS=120

def live_filter(t):
    return and_(RemoteSession.revoked_at.is_(None),RemoteSession.ended_at.is_(None),or_(and_(RemoteSession.consumed_at.is_(None),RemoteSession.expires_at>t),and_(RemoteSession.consumed_at.is_not(None),RemoteSession.last_activity>t-IDLE_SECONDS)))

def close(row,reason,t=None):
    t=now() if t is None else t
    if row.revoked_at is None: row.revoked_at=t
    if row.ended_at is None: row.ended_at=t if row.started_at is None else min(t,(row.last_activity or row.started_at)+IDLE_SECONDS)
    if row.disconnect_reason is None: row.disconnect_reason=reason
    if row.duration_seconds is None: row.duration_seconds=max(0,row.ended_at-row.started_at) if row.started_at is not None else 0

def close_matching(s,reason,**filters):
    q=select(RemoteSession).where(RemoteSession.revoked_at.is_(None))
    for k,v in filters.items(): q=q.where(getattr(RemoteSession,k)==v)
    for row in s.scalars(q): close(row,reason)

def view(row,utc):
    t=now(); end=row.ended_at
    if end is None and row.started_at is not None: end=min(t,(row.last_activity or row.started_at)+IDLE_SECONDS)
    return {'id':row.id,'resource_id':row.resource_id,'method':row.method,'expires_at':utc(row.expires_at),'revoked_at':utc(row.revoked_at),'consumed_at':utc(row.consumed_at),'started_at':utc(row.started_at),'last_activity':utc(row.last_activity),'ended_at':utc(row.ended_at),'duration_seconds':row.duration_seconds if row.duration_seconds is not None else (max(0,end-row.started_at) if row.started_at is not None else 0),'disconnect_reason':row.disconnect_reason,'mock':True}
