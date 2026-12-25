import time
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from backend.database.models import Resource, Job, UsageEvent, RemoteSession, PasswordReset, SecurityEvent
from backend.jobs.worker import run_one
from backend.security.crypto import totp, digest
from backend.tests.test_auth import setup, register, login, headers, admin_login, PW, SECRET, ORIGIN

VM={'name':'demo','os':'ubuntu-24.04','vcpu':2,'ram_mib':2048,'disk_gib':20,'hostname':'demo'}

def write(c,path,data=None,key=None,method='POST'):
    h=headers(c)
    if key: h['Idempotency-Key']=key
    return c.request(method,'/api/v1'+path,headers=h,json=data)

def create(c,key='create-demo-1',body=VM):
    return write(c,'/vms',body,key)

def drain(app):
    for _ in range(30):
        if not run_one(app.state.sessions,app.state.providers): return
    raise AssertionError('queue did not drain')

def data(r,code=200):
    assert r.status_code==code,r.text
    return r.json()['data']

def test_vm_lifecycle_idempotency_events(setup):
    app,c,_=setup;register(c);login(c)
    a=data(create(c),202);rid=a['resource_id']; assert a['state']=='pending'
    assert data(create(c),202)['job_id']==a['job_id']
    assert create(c,body={**VM,'name':'other'}).status_code==409
    assert data(c.get('/api/v1/vms/'+rid))['state']=='creating'
    drain(app);assert data(c.get('/api/v1/jobs/'+a['job_id']))['state']=='succeeded'
    assert data(c.get('/api/v1/vms/'+rid))['state']=='stopped'
    for i,op,state in [(1,'start','running'),(2,'pause','paused'),(3,'resume','running'),(4,'shutdown','stopped')]:
        data(write(c,'/vms/'+rid+'/'+op,key=f'action-demo-{i}'),202);drain(app)
        assert data(c.get('/api/v1/vms/'+rid))['state']==state
    data(write(c,'/vms/'+rid,key='delete-demo-1',method='DELETE'),202);drain(app)
    assert c.get('/api/v1/vms/'+rid).status_code==404
    with app.state.sessions() as s: assert s.scalar(select(func.count()).select_from(UsageEvent))==6
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==0

def test_cross_tenant_and_nested_routes(setup):
    app,c,_=setup;register(c);login(c);j=data(create(c),202);drain(app);rid=j['resource_id']
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as b:
        register(b,'bob');login(b,'bob')
        assert data(b.get('/api/v1/vms'))==[]
        for path in [f'/vms/{rid}',f'/vms/{rid}/metrics',f'/vms/{rid}/network',f'/vms/{rid}/usage',f'/jobs/{j["id"]}']:
            assert b.get('/api/v1'+path).status_code==404
        assert write(b,f'/vms/{rid}/start',key='other-user-key').status_code==404
        assert write(b,f'/vms/{rid}/ssh/session').status_code==404
        assert write(b,f'/jobs/{j["id"]}/cancel').status_code==404
        assert create(b,'invalid-owner-key',{**VM,'owner_id':'alice'}).status_code==422

def test_quota_pending_allocations(setup):
    app,c,_=setup;register(c);login(c)
    for i in range(3): data(create(c,f'create-quota-{i}'),202)
    assert create(c,'create-quota-4').status_code==409
    assert data(c.get('/api/v1/metrics'))['allocated']['vms']==3
    drain(app)

def test_container_image_ownership_and_lifecycle(setup):
    app,c,_=setup;register(c);login(c)
    assert write(c,'/images/pull',{'reference':'file:///etc/shadow'},'bad-pull-1').status_code==422
    img=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'image-pull-1'),202)['resource_id'];drain(app)
    config={'name':'container1','image_id':img,'cpu_limit':0.5,'ram_mib':128,'disk_gib':2}
    r=data(write(c,'/containers',config,'container-create-1'),202)['resource_id'];drain(app)
    assert write(c,'/images/'+img,key='delete-img-1',method='DELETE').status_code==409
    data(write(c,'/containers/'+r+'/start',key='container-start-1'),202);drain(app)
    assert data(c.get('/api/v1/containers/'+r))['state']=='running'
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as b:
        register(b,'bob');login(b,'bob')
        assert write(b,'/containers',config,'bob-create-1').status_code==404
        assert b.get('/api/v1/containers/'+r+'/logs').status_code==404

def test_deactivate_revokes_remote_cancels_queued_and_stops(setup,monkeypatch):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    rid=data(create(c),202)['resource_id'];drain(app)
    data(write(c,'/vms/'+rid+'/start',key='start-demo-1'),202);drain(app)
    ticket=data(write(c,'/vms/'+rid+'/ssh/session'),201)
    pending=data(create(c,'create-demo-2'),202)
    assert admin_login(c).status_code==200
    t=int(time.time())+30;monkeypatch.setattr('backend.main.now',lambda:t)
    data(write(c,f'/admin/users/{uid}/deactivate',{'reason':'test lifecycle','password':PW,'otp':totp(SECRET,t//30)}))
    drain(app)
    with app.state.sessions() as s:
        assert s.get(RemoteSession,ticket['id']).revoked_at is not None
        assert s.get(Job,pending['id']).state=='cancelled'
        assert s.get(Resource,rid).state=='stopped'
    assert data(c.get(f'/api/v1/admin/users/{uid}'))['allocated']['disk_gib']==20  # cancelled unprovisioned VM releases reservation

def test_billing_denial_and_worker_recheck(setup):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    app.state.providers.billing.denied.add(uid)
    assert create(c).status_code==409
    app.state.providers.billing.denied.remove(uid)
    j=data(create(c),202);app.state.providers.billing.denied.add(uid);drain(app)
    assert data(c.get('/api/v1/jobs/'+j['id']))['error']=='policy_changed'

def test_reset_replay_and_session_revocation(setup):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    assert c.post('/api/v1/auth/password-reset',json={'username':'alice'}).status_code==202
    token=app.state.reset_delivery['alice']
    with app.state.sessions() as s:
        row=s.scalar(select(PasswordReset).where(PasswordReset.user_id==uid));assert row.token_hash==digest(token) and row.token_hash!=token
    body={'token':token,'new_password':'Different-password-123!'}
    assert c.post('/api/v1/auth/password-reset/confirm',json=body).status_code==200
    assert c.get('/api/v1/auth/me').status_code==401
    assert c.post('/api/v1/auth/password-reset/confirm',json=body).status_code==400

def test_job_cancel_and_notifications(setup):
    app,c,_=setup;register(c);login(c);j=data(create(c),202)
    assert data(write(c,'/jobs/'+j['id']+'/cancel'))['state']=='cancelled';drain(app)
    assert data(c.get('/api/v1/jobs/'+j['id']))['state']=='cancelled'
    note=data(c.get('/api/v1/notifications'))[0]
    data(write(c,'/notifications/'+note['id']+'/acknowledge'))
    assert data(c.get('/api/v1/notifications'))[0]['acknowledged']

def test_rate_limit_and_security_events(setup,monkeypatch):
    app,c,_=setup
    # Fixed-window policy: exercise all eleven attempts in the same minute.
    # Wall-clock execution speed must not determine whether this test passes.
    t=int(time.time())//60*60+10
    monkeypatch.setattr('backend.main.now',lambda:t)
    for _ in range(10): assert login(c,'unknown').status_code==401
    assert login(c,'unknown').status_code==429
    with app.state.sessions() as s: assert s.scalar(select(func.count()).select_from(SecurityEvent))==11


def test_rate_limit_fixed_window_boundary(setup,monkeypatch):
    from backend.database.models import RateBucket
    app,c,_=setup
    t=int(time.time())//60*60+59
    monkeypatch.setattr('backend.main.now',lambda:t)
    # Populate the bucket through the real endpoint, not by changing its threshold.
    for _ in range(10): assert login(c,'unknown').status_code==401
    assert login(c,'unknown').status_code==429
    t+=1
    assert login(c,'unknown').status_code==401
    with app.state.sessions() as s:
        buckets=s.scalars(select(RateBucket).order_by(RateBucket.window)).all()
        assert [(b.window,b.attempts) for b in buckets]==[(t//60-1,11),(t//60,1)]
        assert s.scalar(select(func.count()).select_from(SecurityEvent))==12

def test_provider_failure_is_not_success(setup,monkeypatch):
    app,c,_=setup;register(c);login(c);j=data(create(c),202)
    def bad(*args): raise RuntimeError('private provider details')
    monkeypatch.setattr(app.state.providers.virtualization,'apply',bad)
    drain(app); r=data(c.get('/api/v1/jobs/'+j['id']))
    assert r['state']=='failed' and r['error']=='provider_failed'
    assert 'private provider details' not in str(r)
    assert data(c.get('/api/v1/vms/'+j['resource_id']))['state']=='failed'
    with app.state.sessions() as s: assert s.scalar(select(func.count()).select_from(UsageEvent))==0

def test_admin_quota_and_confirmed_soft_delete(setup,monkeypatch):
    app,c,_=setup;uid=data(register(c),201)['id'];assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    reauth=lambda: {'reason':'test admin action','password':PW,'otp':totp(SECRET,t//30)}
    assert data(write(c,f'/admin/users/{uid}/quota',{**reauth(),'vms':1},method='PATCH'))['vms']==1
    t+=30; data(write(c,f'/admin/users/{uid}/deactivate',reauth()))
    assert data(c.get(f'/api/v1/admin/users/{uid}/delete-preview'))['preserves_files_and_history']
    t+=30; assert write(c,f'/admin/users/{uid}',reauth(),method='DELETE').status_code==409
    data(write(c,f'/admin/users/{uid}',{**reauth(),'confirm':True},method='DELETE'))
    assert data(c.get(f'/api/v1/admin/users/{uid}'))['status']=='deleted'

def test_dockerfile_and_image_build(setup):
    app,c,_=setup;register(c);login(c)
    d=data(write(c,'/dockerfiles',{'name':'demo','content':'FROM alpine:3.21\nRUN echo hello'}),201)
    j=data(write(c,'/images/build',{'name':'demo-image','dockerfile_id':d['id']},'build-demo-1'),202);drain(app)
    assert data(c.get('/api/v1/images/'+j['resource_id']))['state']=='stopped'
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as b:
        register(b,'bob');login(b,'bob')
        assert b.get('/api/v1/dockerfiles/'+d['id']).status_code==404
        assert write(b,'/images/build',{'name':'demo-image','dockerfile_id':d['id']},'build-demo-2').status_code==404
