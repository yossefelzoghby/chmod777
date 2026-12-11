"""Isolated mock worker. Job state and mock runtime commit atomically.
Real external providers need lease/reconciliation and an idempotent execution contract.
"""
import time
import logging
from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from backend.database.models import User, Resource, Job, JobEvent, UsageEvent, RemoteSession, now
from backend.services.control import finish, job_event, usage, QUOTA_FIELDS, capacity_lock, HOST_CAPACITY
from backend.database.models import Quota
from backend.services.providers import TRANSITIONS

MAX_SYSTEM_STOP_ATTEMPTS = 3
log = logging.getLogger(__name__)

def run_one(factory,providers):
    # Candidate lookup outside the execution transaction. All writes lock owner first.
    with factory() as s:
        candidate=s.execute(select(Job.id,Job.owner_id).where(Job.state=='pending').order_by(Job.created_at,Job.id).limit(1)).first()
    if not candidate: return False
    jid,owner=candidate
    with factory.begin() as s:
        u=s.scalar(select(User).where(User.id==owner).with_for_update())
        j=s.scalar(select(Job).where(Job.id==jid).with_for_update())
        if not j or j.state!='pending': return True
        r=s.scalar(select(Resource).where(Resource.id==j.resource_id).with_for_update())
        if not u or not r or r.owner_id!=owner or j.operation not in TRANSITIONS or (u.status!='active' and not j.system_action) or (j.system_action and j.operation not in {'stop','delete'}):
            finish(s,j,'cancelled','authorization_changed');return True
        if j.operation in {'create','start','restart','resume','pull','build'}:
            capacity_lock(s)
            q=s.get(Quota,owner); used=usage(s,owner); host=usage(s)
            if not q or any(used[k]>getattr(q,k) for k in QUOTA_FIELDS) or any(host[k]>v for k,v in HOST_CAPACITY.items()) or not providers.billing.authorize(s,owner,r.config):
                if r.state=='creating': r.state='failed'
                finish(s,j,'failed','policy_changed');return True
        before=r.state
        j.state='running';job_event(s,j);s.flush()
        try:
            with s.begin_nested():
                provider=providers.virtualization if r.kind=='vm' else providers.podman
                result=provider.apply(s,r,j.operation)
                if result.state != TRANSITIONS[j.operation][1]: raise ValueError('unexpected_runtime_state')
                r.state=result.state;r.engine_ref=result.engine_ref
                if result.state!='running':
                    for remote in s.scalars(select(RemoteSession).where(RemoteSession.resource_id==r.id,RemoteSession.revoked_at.is_(None))): remote.revoked_at=now()
                if r.kind in {'vm','container'}:
                    s.add(UsageEvent(owner_id=owner,resource_id=r.id,resource_type=r.kind,event_type=j.operation,state_before=before,state_after=r.state,allocation={k:r.config[k] for k in ('vcpu','cpu_limit','ram_mib','disk_gib') if k in r.config},job_id=j.id))
                s.flush()
        except SQLAlchemyError:
            # A failed database transaction is not a failed provider operation.
            # Roll back the entire job, including its mock runtime and events.
            raise
        except Exception:
            if j.system_action and j.operation == 'stop':
                attempts = s.scalar(select(func.count()).select_from(JobEvent).where(JobEvent.job_id == j.id, JobEvent.state == 'running'))
                if attempts < MAX_SYSTEM_STOP_ATTEMPTS:
                    j.state = 'pending'
                    j.error = 'provider_retry_pending'
                    job_event(s,j)
                    return True
            if r.state=='creating': r.state='failed'
            finish(s,j,'failed','provider_failed')
        else: finish(s,j,'succeeded')
    return True

def main():
    from backend.main import create_app, Settings
    app=create_app(Settings.from_env())
    while True:
        try:
            if not run_one(app.state.sessions,app.state.providers): time.sleep(1)
        except OperationalError:
            # Do not disclose connection strings or credentials in logs.
            log.warning('Database operation failed; retrying worker poll')
            time.sleep(2)

if __name__=='__main__': main()
