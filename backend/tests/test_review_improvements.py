import time
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from backend.tests.test_auth import setup, register, login, headers, admin_login, PW, SECRET, ORIGIN
from backend.tests.test_platform import VM, data, write, create, drain
from backend.security.crypto import totp
from backend.database.models import Quota, Reservation, Resource, RemoteSession, SecurityEvent, RateBucket, VMDisk, ContainerVolume, MockWallet, UsageEvent
from backend.services.catalog import CATALOG
from backend.events.delivery import pending_events, acknowledge
from backend.admin.prune_rate_limits import prune

@pytest.mark.parametrize('os_id',list(CATALOG))
def test_all_required_os(setup,os_id):
    app,c,_=setup;register(c);login(c)
    t=CATALOG[os_id];body={**VM,'os':os_id,'vcpu':t['min_vcpu'],'ram_mib':t['min_ram_mib'],'disk_gib':t['min_disk_gib'],'access_method':t['access_methods'][0]}
    assert len(data(c.get('/api/v1/os/templates')))==13
    j=data(create(c,'create-os-1',body),202);drain(app)
    assert data(c.get('/api/v1/jobs/'+j['id']))['state']=='succeeded'
    assert data(c.get('/api/v1/os/templates/'+os_id))['tpm_required']==t['tpm_required']

@pytest.mark.parametrize('method,allowed',[('ssh',{'ssh'}),('vnc',{'vnc'}),('both',{'ssh','vnc'})])
def test_remote_policy(setup,method,allowed):
    app,c,_=setup;register(c);login(c)
    rid=data(create(c,body={**VM,'access_method':method}),202)['resource_id'];drain(app)
    data(write(c,f'/vms/{rid}/start',key='remote-start-1'),202);drain(app)
    for m in ('ssh','vnc'):
        result=write(c,f'/vms/{rid}/{m}/session')
        assert result.status_code==(201 if m in allowed else 403)


def test_remote_consumption_duration_expiration(setup,monkeypatch):
    app,c,_=setup;register(c);login(c)
    rid=data(create(c),202)['resource_id'];drain(app);data(write(c,f'/vms/{rid}/start',key='remote-start-1'),202);drain(app)
    ticket=data(write(c,f'/vms/{rid}/ssh/session'),201);sid=ticket['id'];path=f'/sessions/{sid}'
    t=int(time.time());monkeypatch.setattr('backend.api.platform.now',lambda:t);monkeypatch.setattr('backend.services.remote.now',lambda:t)
    data(write(c,path+'/mock-consume',{'ticket':ticket['ticket']}))
    assert write(c,path+'/mock-consume',{'ticket':ticket['ticket']}).status_code==409
    t+=25;data(write(c,path+'/mock-heartbeat'));t+=10
    assert data(write(c,path,method='DELETE'))['duration_seconds']==35
    expired=data(write(c,f'/vms/{rid}/ssh/session'),201);t+=61
    assert write(c,f'/sessions/{expired["id"]}/mock-consume',{'ticket':expired['ticket']}).status_code==409


def test_template_toggle_and_invalid_minimum(setup,monkeypatch):
    app,c,_=setup;register(c);login(c)
    assert create(c,body={**VM,'ram_mib':256}).status_code==422
    assert write(c,'/admin/os/templates/ubuntu-24.04',{'enabled':False,'reason':'disable','password':PW,'otp':'123456'},method='PATCH').status_code==403
    assert admin_login(c).status_code==200
    t=int(time.time())+30;monkeypatch.setattr('backend.main.now',lambda:t)
    data(write(c,'/admin/os/templates/ubuntu-24.04',{'enabled':False,'reason':'test disable','password':PW,'otp':totp(SECRET,t//30)},method='PATCH'))
    assert data(c.get('/api/v1/os/templates/ubuntu-24.04'))['available'] is False
    assert create(c).status_code==422


def test_vm_import_resize_metrics(setup):
    app,c,_=setup;register(c);login(c)
    body={**VM,'username':'clouduser','access_method':'both'}
    j=data(write(c,'/vms/import',body,'vm-import-1'),202);rid=j['resource_id'];drain(app)
    assert write(c,f'/vms/{rid}',{'disk_gib':5},key='shrink-1',method='PATCH').status_code==422
    data(write(c,f'/vms/{rid}',{'vcpu':3,'ram_mib':4096},key='resize-legacy-1',method='PATCH'),202);drain(app)
    assert data(c.get('/api/v1/vms/'+rid))['config']['vcpu']==3
    data(write(c,f'/vms/{rid}/disk/expand',{'disk_gib':30},key='expand-legacy-1'),202);drain(app)
    assert data(c.get('/api/v1/vms/'+rid))['config']['disk_gib']==30
    with app.state.sessions() as s: assert s.get(VMDisk,rid).size_gib==30
    assert data(c.get(f'/api/v1/vms/{rid}/metrics'))['disk_allocated_gib']==30
    assert write(c,'/vms/import',{**body,'host_path':'/etc/shadow'},'bad-import-1').status_code==422


def test_image_reference_quota_and_search(setup):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    with app.state.sessions.begin() as s: s.get(Quota,uid).disk_gib=4
    reference='docker.io/library/'+'a'*150+':latest'
    j=data(write(c,'/images/pull',{'reference':reference},'long-image-1'),202);drain(app)
    assert data(c.get('/api/v1/images/'+j['resource_id']))['name']==reference
    assert write(c,'/images/pull',{'reference':'docker.io/library/'+'a'*190+':latest'},'too-long-1').status_code==422
    assert len(data(c.get('/api/v1/images/search'))['results'])==1
    assert all(isinstance(x,str) for x in data(c.get('/api/v1/registry/search'))['results'])
    data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'image-pull-2'),202)
    assert write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'image-pull-3').status_code==409


def test_failed_image_releases_reservation(setup,monkeypatch):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    with app.state.sessions.begin() as s: s.get(Quota,uid).disk_gib=2
    j=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'image-pull-1'),202)
    def bad(*args): raise ValueError('mock failure')
    monkeypatch.setattr(app.state.providers.podman,'apply',bad);drain(app)
    with app.state.sessions() as s: assert s.get(Reservation,j['resource_id']).released_at is not None
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==0


def test_container_network_volume_and_sharing(setup):
    app,c,_=setup;register(c);login(c)
    d=data(write(c,'/dockerfiles',{'name':'cf','content':'FROM alpine','format':'Containerfile'}),201)
    img=data(write(c,'/images/build',{'name':'built','dockerfile_id':d['id']},'build-img-1'),202)['resource_id'];drain(app)
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as b:
        bid=data(register(b,'bob'),201)['id'];login(b,'bob')
        assert data(b.get('/api/v1/images/search'))['results']==[]
        data(write(c,f'/images/{img}/share/{bid}'))
        assert len(data(b.get('/api/v1/images/search'))['results'])==1
        net=data(write(b,'/networks',{'name':'isolated'}),201)['id']
        cfg={'name':'container','image_id':img,'cpu_limit':1,'ram_mib':128,'disk_gib':2,'command':['echo','hello'],'environment':{'MODE':'test'},'ports':[{'container_port':8080}],'volumes':[{'name':'data','target':'/data','size_gib':5}],'restart_policy':'on-failure','network_id':net}
        for bad in ({'privileged':True},{'network_mode':'host'},{'volumes':[{'name':'bad','target':'/var/run/docker.sock','size_gib':1}]},{'ports':[{'container_port':99999}]},{'environment':{'INVALID KEY':'x'}}):
            assert write(b,'/containers',{**cfg,**bad},'bad-container-1').status_code==422
        j=data(write(b,'/containers',cfg,'good-container-1'),202);drain(app)
        assert data(b.get('/api/v1/jobs/'+j['id']))['state']=='succeeded'
        assert data(b.get('/api/v1/metrics'))['allocated']['disk_gib']==7
        assert 'environment' not in data(b.get('/api/v1/containers/'+j['resource_id']))['config']
        assert write(c,'/containers',cfg,'other-net-1').status_code==404
        assert write(c,f'/images/{img}',key='image-delete-1',method='DELETE').status_code==409
        assert data(b.get('/api/v1/images/'+img+'/scan'))['verdict']=='unknown'


def test_admin_billing_and_security_events(setup,monkeypatch):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    assert data(c.get('/api/v1/billing/wallet'))['balance_milli']==1000000
    assert data(write(c,'/billing/estimate',{'resource_type':'vm','hours':2}))['estimated_milli']==2000
    assert c.get('/api/v1/admin/billing').status_code==403
    j=data(create(c),202)
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as b:
        bid=data(register(b,'bob'),201)['id'];login(b,'bob');assert b.get('/api/v1/vms/'+j['resource_id']).status_code==404
    with app.state.sessions() as s: assert s.scalar(select(SecurityEvent).where(SecurityEvent.actor_id==bid,SecurityEvent.code=='http_404'))
    assert admin_login(c).status_code==200
    t=int(time.time())+30;monkeypatch.setattr('backend.main.now',lambda:t)
    body={'reason':'test credit','password':PW,'otp':totp(SECRET,t//30),'amount_milli':2500}
    assert data(write(c,f'/admin/users/{uid}/credits',body,key='credit-001'))['balance_milli']==1002500
    assert data(c.get(f'/api/v1/admin/users/{uid}/billing'))['transactions']['records'][0]['amount_milli']==2500
    t+=30;body['otp']=totp(SECRET,t//30)
    assert data(write(c,f'/admin/users/{uid}/credits',body,key='credit-001'))['replayed']
    assert data(c.get(f'/api/v1/admin/users/{uid}/billing'))['wallet']['balance_milli']==1002500
    t+=30;data(write(c,'/admin/pricing/vm',{'reason':'test pricing','password':PW,'otp':totp(SECRET,t//30),'rate_milli':500},method='PATCH'))
    assert data(write(c,'/billing/estimate',{'resource_type':'vm','hours':2}))['estimated_milli']==1000
    assert data(c.get('/api/v1/admin/infrastructure'))['mock']


def test_delivery_ack_and_prune(setup):
    app,c,_=setup;register(c);login(c);data(create(c),202);drain(app)
    with app.state.sessions.begin() as s:
        events=pending_events(s);assert len(events)==1
        acknowledge(s,events[0]['event_id']);acknowledge(s,events[0]['event_id']);assert pending_events(s)==[]
        s.add_all([RateBucket(key='old',window=1,attempts=1),RateBucket(key='new',window=1999,attempts=1)]);s.flush()
        assert prune(s,2000*60)==1
        assert s.get(RateBucket,('new',1999)) is not None


def test_host_capacity_provider_and_volume_quota(setup,monkeypatch):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    caps=app.state.providers.host.capacity();caps['disk_gib']=2
    monkeypatch.setattr(app.state.providers.host,'capacity',lambda:caps)
    j=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'image-host-1'),202);drain(app)
    assert write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'image-host-2').status_code==409
    caps['disk_gib']=1000
    with app.state.sessions.begin() as s: s.get(Quota,uid).disk_gib=6
    cfg={'name':'c','image_id':j['resource_id'],'cpu_limit':1,'ram_mib':128,'disk_gib':2,'volumes':[{'name':'data','target':'/data','size_gib':3}]}
    assert write(c,'/containers',cfg,'volume-quota-1').status_code==409


def test_worker_rechecks_disabled_os_and_releases_failed_reservation(setup):
    from backend.database.models import OSTemplate
    app,c,_=setup;register(c);login(c);j=data(create(c),202)
    with app.state.sessions.begin() as s: s.add(OSTemplate(id='ubuntu-24.04',enabled=False,metadata_json=CATALOG['ubuntu-24.04']))
    drain(app)
    assert data(c.get('/api/v1/jobs/'+j['id']))['state']=='failed'
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==0


def test_delivery_retry_after_consumer_failure(setup):
    from backend.events.delivery import deliver_batch
    app,c,_=setup;register(c);login(c);data(create(c),202);drain(app)
    class Consumer:
        accepted=False
        def consume(self,event): return self.accepted
    consumer=Consumer()
    assert deliver_batch(app.state.sessions,consumer)==0
    with app.state.sessions() as s: assert len(pending_events(s))==1
    consumer.accepted=True
    assert deliver_batch(app.state.sessions,consumer)==1
    assert deliver_batch(app.state.sessions,consumer)==0
