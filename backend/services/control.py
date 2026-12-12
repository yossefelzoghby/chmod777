import json, hashlib, secrets
from sqlalchemy import select, text, func, update
from backend.database.models import User, Quota, Resource, Job, JobEvent, UsageEvent, Notification, RemoteSession, Reservation, MockRuntime, VMDisk, now
from backend.services.providers import TRANSITIONS

QUOTA_FIELDS=('vms','containers','vcpu','ram_mib','disk_gib','remote_sessions')
# Conservative demonstration capacity; real host telemetry is an integration requirement.
from backend.services.providers import MockHostCapacity
from backend.services.remote import live_filter, close_matching

def fingerprint(operation, payload): return hashlib.sha256(json.dumps([operation,payload],sort_keys=True,separators=(',',':')).encode()).hexdigest()

def usage(s,owner=None):
    q=select(Resource).where(Resource.state!='deleted',Resource.kind.in_(['vm','container','image']))
    if owner: q=q.where(Resource.owner_id==owner)
    values={k:0 for k in QUOTA_FIELDS}
    for r in s.scalars(q):
        reservation=s.get(Reservation,r.id)
        if reservation and reservation.released_at is not None: continue
        for k,v in (reservation.allocation if reservation else allocation(r.kind,r.config)).items(): values[k]+=v
    q=select(func.count()).select_from(RemoteSession).where(live_filter(now()))
    if owner: q=q.where(RemoteSession.owner_id==owner)
    values['remote_sessions']=s.scalar(q)
    return values

def allocation(kind,config):
    if kind=='image': return {'disk_gib':config.get('disk_gib',2)}
    if kind not in {'vm','container'}: return {}
    return {'vms' if kind=='vm' else 'containers':1,'vcpu':config.get('vcpu',config.get('cpu_limit',0)),'ram_mib':config['ram_mib'],'disk_gib':config['disk_gib']+sum(v['size_gib'] for v in config.get('volumes',[]))}

def capacity_lock(s):
    if s.bind.dialect.name=='postgresql': s.execute(text('SELECT pg_advisory_xact_lock(770006)'))

def check_capacity(s,owner,delta,host_provider=None):
    capacity_lock(s)
    q=s.get(Quota,owner)
    if not q: return False
    u=usage(s,owner); h=usage(s)
    host=(host_provider or MockHostCapacity()).capacity()
    return all(u[k]+v<=getattr(q,k) and h[k]+v<=host[k] for k,v in delta.items())

def job_event(s,j):
    s.add(JobEvent(job_id=j.id,state=j.state))

def enqueue(s,owner,resource,operation,key,fp,system=False,payload=None):
    j=Job(owner_id=owner,resource_id=resource.id,operation=operation,idempotency_key=key,fingerprint=fp,system_action=system,operation_payload=payload)
    s.add(j);s.flush();job_event(s,j)
    return j

def pending(s,rid):
    return s.scalar(select(Job.id).where(Job.resource_id==rid,Job.state.in_(['pending','running'])).limit(1))

def finish(s,j,state,error=None):
    j.state=state;j.error=error;j.finished_at=now();job_event(s,j)
    s.add(Notification(owner_id=j.owner_id,code='job_'+state,job_id=j.id))

def revoke_remote(s,owner):
    close_matching(s,'account_revoked',owner_id=owner)

def deactivate_work(s,owner):
    capacity_lock(s)
    revoke_remote(s,owner)
    for j in s.scalars(select(Job).where(Job.owner_id==owner,Job.state=='pending',Job.system_action.is_(False))):
        r=s.get(Resource,j.resource_id)
        if r: cancel_reservation(s,r,j)
        finish(s,j,'cancelled','account_inactive')
    for r in s.scalars(select(Resource).where(Resource.owner_id==owner,Resource.kind.in_(['vm','container']),Resource.state.in_(['running','paused']))):
        if not pending(s,r.id): enqueue(s,owner,r,'stop','system-'+secrets.token_hex(16),fingerprint('stop',r.id),True)


def release_failed(s,r,confirmed_no_runtime=False):
    # Never release an allocation if runtime absence has not been confirmed.
    row=s.get(Reservation,r.id)
    if row and confirmed_no_runtime: row.released_at=now()

def cancel_reservation(s,r,j):
    # Only used in the explicitly guarded transactional mock environment.
    if j.operation=='configure':
        row=s.get(Reservation,r.id)
        if row: row.allocation=allocation(r.kind,r.config)
    elif r.state=='creating' and j.operation in {'create','pull','build'}:
        r.state='failed'
        release_failed(s,r,confirmed_no_runtime=s.get(MockRuntime,r.id) is None)

def configure_snapshot(s,r,config):
    r.config=config
    s.merge(VMDisk(resource_id=r.id,size_gib=config['disk_gib']))
    s.merge(Reservation(resource_id=r.id,allocation=allocation('vm',config)))

def emit_usage(s,r,j,before):
    # Owner and capacity locks serialize all new events for a resource. Legacy events have no source sequence.
    seq=(s.scalar(select(func.max(UsageEvent.source_sequence)).where(UsageEvent.resource_id==r.id)) or 0)+1
    s.add(UsageEvent(source_sequence=seq,owner_id=r.owner_id,resource_id=r.id,resource_type=r.kind,event_type=j.operation,state_before=before,state_after=r.state,allocation={**{k:r.config[k] for k in ('vcpu','cpu_limit','ram_mib') if k in r.config},'disk_gib':r.config.get('disk_gib',2)+sum(v['size_gib'] for v in r.config.get('volumes',[]))},job_id=j.id))


def image_in_use(s,image_id,owner=None):
    q=select(Resource).where(Resource.kind=='container',Resource.state!='deleted')
    if owner is not None: q=q.where(Resource.owner_id==owner)
    for r in s.scalars(q):
        if r.config.get('image_id')!=image_id: continue
        reservation=s.get(Reservation,r.id)
        if reservation and reservation.released_at is not None and r.state=='failed': continue
        return True
    return False
