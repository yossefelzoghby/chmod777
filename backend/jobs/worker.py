"""Isolated mock worker. Job state and mock runtime commit atomically.
Real external providers need lease/reconciliation and an idempotent execution contract.
"""
import time
import logging
from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from backend.database.models import User, Resource, Job, JobEvent, UsageEvent, RemoteSession, Reservation, MockRuntime, Notification, now
from backend.services.control import finish, job_event, usage, QUOTA_FIELDS, capacity_lock, release_failed, cancel_reservation, configure_snapshot, emit_usage, allocation, image_in_use, fingerprint
from backend.database.models import Quota, ImageAccess, TenantNetwork
from backend.services.providers import TRANSITIONS, OperationContext
from backend.services.catalog import validate
from backend.services.remote import close_matching

MAX_SYSTEM_STOP_ATTEMPTS = 3
log = logging.getLogger(__name__)

def run_one(factory,providers):
    # Candidate lookup outside the execution transaction. All writes lock owner first.
    with factory() as s:
        candidate=s.execute(select(Job.id,Job.owner_id).where(Job.state=='pending').order_by(Job.created_at,Job.id).limit(1)).first()
    if not candidate: return False
    jid,owner=candidate
    with factory.begin() as s:
        u=s.scalar(select(User.status).where(User.id==owner).with_for_update())
        j=s.scalar(select(Job).where(Job.id==jid).with_for_update())
        if not j or j.state!='pending': return True
        r=s.scalar(select(Resource).where(Resource.id==j.resource_id).with_for_update())
        if not u or not r or r.owner_id!=owner or j.operation not in {*TRANSITIONS,'configure'} or (u!='active' and not j.system_action) or (j.system_action and j.operation not in {'stop','delete'}):
            if r and r.owner_id==owner:
                capacity_lock(s);cancel_reservation(s,r,j)
            finish(s,j,'cancelled','authorization_changed');return True
        capacity_lock(s)
        allowed={'vm':{'create','start','shutdown','force-stop','stop','restart','pause','resume','delete','configure'},'container':{'create','start','stop','restart','pause','resume','delete'},'image':{'pull','build','delete'}}
        if j.operation not in allowed.get(r.kind,set()):
            finish(s,j,'failed','operation_not_allowed');return True
        if r.kind=='image' and j.operation=='delete' and image_in_use(s,r.id):
            finish(s,j,'failed','image_in_use');return True
        if r.kind=='container' and j.operation in {'create','start','restart','resume'}:
            if 'environment' in r.config:
                if r.state=='creating':
                    r.state='failed';release_failed(s,r,confirmed_no_runtime=providers.podman.confirms_absent(s,r))
                finish(s,j,'failed','unprotected_environment');return True
            image=s.get(Resource,r.config.get('image_id'))
            network=s.get(TenantNetwork,r.config['network_id']) if r.config.get('network_id') else None
            if not image or image.kind!='image' or image.state!='stopped' or (image.owner_id!=owner and not s.get(ImageAccess,(image.id,owner))) or (r.config.get('network_id') and (not network or network.owner_id!=owner or not network.enabled)):
                if r.state=='creating': r.state='failed';release_failed(s,r,confirmed_no_runtime=providers.podman.confirms_absent(s,r))
                finish(s,j,'failed','dependency_unavailable');return True
        provider=providers.virtualization if r.kind=='vm' else providers.podman
        config=r.config
        if j.operation=='configure':
            from backend.schemas.resources import VMUpdate
            try:
                payload=VMUpdate.model_validate(j.operation_payload).model_dump(exclude_none=True)
                change={k:v for k,v in payload.items() if k!='name'}
                config={**r.config,**change}
                row=s.get(Reservation,r.id)
                expected={k:max(v,allocation('vm',r.config)[k]) for k,v in allocation('vm',config).items()}
                if not change or j.fingerprint!=fingerprint('configure',[r.id,payload]) or r.kind!='vm' or r.state!='stopped' or config['disk_gib']<r.config['disk_gib'] or not validate(s,config,False) or not row or row.released_at is not None or row.allocation!=expected: raise ValueError()
            except (ValueError,TypeError):
                cancel_reservation(s,r,j);finish(s,j,'failed','invalid_configuration');return True
        if j.operation in {'create','start','restart','resume','pull','build','configure'}:
            q=s.get(Quota,owner); used=usage(s,owner); host=usage(s)
            balance_ok=providers.billing.authorize(s,owner,{"resource_type":r.kind,"allocation":allocation(r.kind,config),"operation":j.operation})
            if not q or any(used[k]>getattr(q,k) for k in QUOTA_FIELDS) or any(host[k]>v for k,v in providers.host.capacity().items()) or not balance_ok or (r.kind=='vm' and j.operation=='create' and not validate(s,r.config)):
                if r.state=='creating':
                    r.state='failed';release_failed(s,r,confirmed_no_runtime=provider.confirms_absent(s,r))
                if j.operation=='configure': cancel_reservation(s,r,j)
                if not balance_ok: s.add(Notification(owner_id=owner,code='insufficient_balance',job_id=j.id))
                finish(s,j,'failed','policy_changed');return True
        before=r.state
        j.state='running';job_event(s,j);s.flush()
        try:
            with s.begin_nested():
                context=OperationContext(j.id,owner,r.id,j.operation,j.system_action,j.idempotency_key)
                result=provider.execute(s,context,r,config if j.operation=='configure' else None)
                if result.state != ('stopped' if j.operation=='configure' else TRANSITIONS[j.operation][1]): raise ValueError('unexpected_runtime_state')
                if j.operation=='configure':
                    configure_snapshot(s,r,config)
                    if 'name' in payload: r.name=payload['name']
                r.state=result.state;r.engine_ref=result.engine_ref
                if result.state!='running':
                    close_matching(s,'resource_stopped',resource_id=r.id)
                if result.state=='deleted':
                    reservation=s.get(Reservation,r.id)
                    if reservation: reservation.released_at=now()
                if r.kind in {'vm','container','image'}:
                    emit_usage(s,r,j,before)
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
            if r.state=='creating':
                r.state='failed';release_failed(s,r,confirmed_no_runtime=provider.confirms_absent(s,r))
            if j.operation=='configure': cancel_reservation(s,r,j)
            finish(s,j,'failed','provider_failed')
        else: finish(s,j,'succeeded')
    return True

def main():
    import os
    from backend.services.providers import mock_providers
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    database_url=os.environ['DATABASE_URL']
    if os.getenv('APP_MODE','development')!='development' or not database_url.startswith('postgresql'):
        raise RuntimeError('Only isolated PostgreSQL development worker is enabled')
    # The mock worker needs no MFA key or secret decryption capability.
    engine=create_engine(database_url,hide_parameters=True,pool_pre_ping=True)
    with engine.connect() as conn:
        if conn.execute(text('SELECT current_user')).scalar_one()!='chmod777_worker':
            raise RuntimeError('Worker requires chmod777_worker database identity')
    factory=sessionmaker(engine,expire_on_commit=False)
    providers=mock_providers()
    from backend.services.health import beat
    from uuid import uuid4
    worker_id=str(uuid4())
    next_heartbeat=0
    while True:
        try:
            if time.monotonic()>=next_heartbeat:
                beat(factory,worker_id);next_heartbeat=time.monotonic()+10
            if not run_one(factory,providers): time.sleep(1)
        except OperationalError:
            # Do not disclose connection strings or credentials in logs.
            log.warning('Database operation failed; retrying worker poll')
            time.sleep(2)

if __name__=='__main__': main()
