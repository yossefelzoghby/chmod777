import json, hashlib, secrets
from sqlalchemy import select, text, func, update
from backend.database.models import User, Quota, Resource, Job, JobEvent, UsageEvent, Notification, RemoteSession, now
from backend.services.providers import TRANSITIONS

QUOTA_FIELDS=('vms','containers','vcpu','ram_mib','disk_gib','remote_sessions')
# Conservative demonstration capacity; real host telemetry is an integration requirement.
HOST_CAPACITY={'vms':32,'containers':64,'vcpu':64,'ram_mib':131072,'disk_gib':2000}

def fingerprint(operation, payload): return hashlib.sha256(json.dumps([operation,payload],sort_keys=True,separators=(',',':')).encode()).hexdigest()

def usage(s,owner=None):
    q=select(Resource).where(Resource.state!='deleted',Resource.kind.in_(['vm','container']))
    if owner: q=q.where(Resource.owner_id==owner)
    values={k:0 for k in QUOTA_FIELDS}
    for r in s.scalars(q):
        for k,v in allocation(r.kind,r.config).items(): values[k]+=v
    q=select(func.count()).select_from(RemoteSession).where(RemoteSession.revoked_at.is_(None),RemoteSession.expires_at>now())
    if owner: q=q.where(RemoteSession.owner_id==owner)
    values['remote_sessions']=s.scalar(q)
    return values

def allocation(kind,config):
    if kind not in {'vm','container'}: return {}
    return {'vms' if kind=='vm' else 'containers':1,'vcpu':config.get('vcpu',config.get('cpu_limit',0)),'ram_mib':config['ram_mib'],'disk_gib':config['disk_gib']}

def capacity_lock(s):
    if s.bind.dialect.name=='postgresql': s.execute(text('SELECT pg_advisory_xact_lock(770006)'))

def check_capacity(s,owner,delta):
    capacity_lock(s)
    q=s.get(Quota,owner)
    if not q: return False
    u=usage(s,owner); h=usage(s)
    return all(u[k]+v<=getattr(q,k) and (k not in HOST_CAPACITY or h[k]+v<=HOST_CAPACITY[k]) for k,v in delta.items())

def job_event(s,j):
    s.add(JobEvent(job_id=j.id,state=j.state))

def enqueue(s,owner,resource,operation,key,fp,system=False):
    j=Job(owner_id=owner,resource_id=resource.id,operation=operation,idempotency_key=key,fingerprint=fp,system_action=system)
    s.add(j);s.flush();job_event(s,j)
    return j

def pending(s,rid):
    return s.scalar(select(Job.id).where(Job.resource_id==rid,Job.state.in_(['pending','running'])).limit(1))

def finish(s,j,state,error=None):
    j.state=state;j.error=error;j.finished_at=now();job_event(s,j)
    s.add(Notification(owner_id=j.owner_id,code='job_'+state,job_id=j.id))

def revoke_remote(s,owner):
    s.execute(update(RemoteSession).where(RemoteSession.owner_id==owner,RemoteSession.revoked_at.is_(None)).values(revoked_at=now()))

def deactivate_work(s,owner):
    revoke_remote(s,owner)
    for j in s.scalars(select(Job).where(Job.owner_id==owner,Job.state=='pending',Job.system_action.is_(False))):
        r=s.get(Resource,j.resource_id)
        if r and r.state=='creating': r.state='failed'
        finish(s,j,'cancelled','account_inactive')
    for r in s.scalars(select(Resource).where(Resource.owner_id==owner,Resource.kind.in_(['vm','container']),Resource.state.in_(['running','paused']))):
        if not pending(s,r.id): enqueue(s,owner,r,'stop','system-'+secrets.token_hex(16),fingerprint('stop',r.id),True)
