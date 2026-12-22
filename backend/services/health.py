"""Restricted synthetic database/worker status. No topology or credentials."""
from sqlalchemy import select,func,text
from backend.database.models import WorkerHeartbeat,now

def beat(factory,worker_id,epoch=None):
    with factory.begin() as s:
        s.merge(WorkerHeartbeat(id=worker_id,last_seen=now() if epoch is None else epoch))

def status(s,epoch=None):
    t=now() if epoch is None else epoch
    db_ok=s.execute(text('SELECT 1')).scalar_one()==1
    last=s.scalar(select(func.max(WorkerHeartbeat.last_seen)))
    return {'mock':True,'database':'healthy' if db_ok else 'unavailable',
            'worker':'unseen' if last is None else ('healthy' if t-60<=last<=t+5 else 'stale'),
            'worker_last_seen':last,'heartbeat_timeout_seconds':60}
