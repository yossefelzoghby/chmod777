import time
import pytest
from sqlalchemy import select
from backend.tests.test_auth import setup,register,login,admin_login,PW,SECRET
from backend.tests.test_platform import create,data,write,drain,VM
from backend.database.models import Resource,Reservation,MockDebit,MockWallet,UsageEvent,Quota,PasswordReset
from backend.security.crypto import totp

@pytest.mark.parametrize('kind',['vm','image','container'])
def test_cancel_releases_confirmed_uncreated_allocation(setup,kind):
    app,c,_=setup;register(c);login(c)
    if kind=='vm': j=data(create(c),202);baseline=0
    elif kind=='image': j=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'cancel-image-1'),202);baseline=0
    else:
        img=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'cancel-img-2'),202);drain(app);baseline=2
        j=data(write(c,'/containers',{'name':'cancel','image_id':img['resource_id'],'cpu_limit':1,'ram_mib':128,'disk_gib':2,'volumes':[{'name':'data','target':'/data','size_gib':3}]},'cancel-container-1'),202)
    data(write(c,'/jobs/'+j['id']+'/cancel'));drain(app)
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==baseline
    with app.state.sessions() as s: assert s.get(Reservation,j['resource_id']).released_at is not None

@pytest.mark.parametrize('outcome',['success','cancel','failure'])
def test_worker_configure_reservations_and_usage(setup,monkeypatch,outcome):
    app,c,_=setup;register(c);login(c);rid=data(create(c),202)['resource_id'];drain(app)
    p='/vms/'+rid+'/configure';j=data(write(c,p,{'disk_gib':30,'ram_mib':4096},'resize-async-1'),202)
    assert data(write(c,p,{'disk_gib':30,'ram_mib':4096},'resize-async-1'),202)['id']==j['id']
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==30
    if outcome=='cancel': data(write(c,'/jobs/'+j['id']+'/cancel'))
    elif outcome=='failure':
        def fail(*args): raise ValueError('synthetic failure')
        monkeypatch.setattr(app.state.providers.virtualization,'configure',fail)
    drain(app)
    assert data(c.get('/api/v1/jobs/'+j['id']))['state']=={'success':'succeeded','failure':'failed','cancel':'cancelled'}[outcome]
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==(30 if outcome=='success' else 20)
    with app.state.sessions() as s:
        event=s.scalar(select(UsageEvent).where(UsageEvent.job_id==j['id']))
        if outcome=='success': assert event.event_type=='configure' and event.allocation['disk_gib']==30
        else: assert event is None

def test_patch_configure_emits_only_confirmed_event(setup):
    app,c,_=setup;register(c);login(c);rid=data(create(c),202)['resource_id'];drain(app)
    j=data(write(c,'/vms/'+rid,{'disk_gib':25},key='patch-resize-1',method='PATCH'),202)
    with app.state.sessions() as s: assert s.scalar(select(UsageEvent).where(UsageEvent.job_id==j['id'])) is None
    drain(app)
    with app.state.sessions() as s:
        event=s.scalar(select(UsageEvent).where(UsageEvent.event_type=='configure'));assert event.allocation['disk_gib']==25

def test_registry_provider_delegation(setup,monkeypatch):
    app,c,_=setup;register(c);login(c)
    monkeypatch.setattr(app.state.providers.podman,'registry_search',lambda q:{'mock':True,'results':[q]})
    assert data(c.get('/api/v1/registry/search?q=sentinel'))['results']==['sentinel']

def test_billing_posted_fixture_summary_and_admin_permissions(setup,monkeypatch):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    with app.state.sessions.begin() as s:
        s.add(MockDebit(owner_id=uid,amount_milli=750));s.get(MockWallet,uid).balance_milli=999250
    assert data(c.get('/api/v1/billing/summary'))['spending_milli']==750
    assert data(c.get('/api/v1/billing/transactions'))['records'][0]['amount_milli']==-750
    assert c.get('/api/v1/admin/billing').status_code==403
    assert admin_login(c).status_code==200
    assert data(c.get('/api/v1/admin/billing'))['transactions']['records'][0]['owner_id']==uid
    t=int(time.time())+30;monkeypatch.setattr('backend.main.now',lambda:t)
    data(write(c,'/admin/pricing',{'resource_type':'vm','rate_milli':500,'reason':'synthetic pricing','password':PW,'otp':totp(SECRET,t//30)},method='PATCH'))
    assert data(c.get('/api/v1/admin/users/'+uid+'/billing'))['summary']['spending_milli']==750

def test_failed_reset_delivery_invalidates_token(setup):
    app,c,_=setup;register(c)
    class FailingDelivery:
        def resolve_verified_destination(self,*args): return 'synthetic-destination'
        def deliver(self,*args): raise RuntimeError('sensitive error')
    app.state.reset_delivery=FailingDelivery()
    assert c.post('/api/v1/auth/password-reset',json={'username':'alice'}).status_code==202
    with app.state.sessions() as s: assert s.scalar(select(PasswordReset)).used_at is not None

def test_container_host_port_conflicts_and_release(setup):
    app,c,_=setup;register(c);login(c)
    img=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'port-img-1'),202);drain(app)
    cfg={'name':'demo','image_id':img['resource_id'],'cpu_limit':1,'ram_mib':128,'disk_gib':2,'ports':[{'container_port':8080,'requested_host_port':18080}]}
    j=data(write(c,'/containers',cfg,'port-one-1'),202)
    assert write(c,'/containers',cfg,'port-two-1').status_code==409
    data(write(c,'/jobs/'+j['id']+'/cancel'))
    data(write(c,'/containers',cfg,'port-three-1'),202)
    assert write(c,'/containers',{**cfg,'cpu_limit':True},'port-four-1').status_code==422

def test_ordered_usage_delivery_blocks_later_events_on_failed_ack(setup):
    from backend.events.delivery import deliver_batch,pending_events
    app,c,_=setup;register(c);login(c);rid=data(create(c),202)['resource_id'];drain(app)
    data(write(c,'/vms/'+rid+'/start',key='order-start-1'),202);drain(app)
    seen=[]
    class Consumer:
        def consume(self,e): seen.append(e['reconciliation']['source_sequence']);return False
    assert deliver_batch(app.state.sessions,Consumer())==0
    assert seen==[1]
    with app.state.sessions() as s: assert [e['reconciliation']['source_sequence'] for e in pending_events(s)]==[1,2]

def test_insufficient_balance_notification_on_api_denial(setup):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    with app.state.sessions.begin() as s: s.get(MockWallet,uid).balance_milli=0
    assert create(c).status_code==409
    assert any(n['code']=='insufficient_balance' for n in data(c.get('/api/v1/notifications')))

def test_cancelled_container_does_not_block_image_cleanup(setup):
    app,c,_=setup;register(c);login(c)
    image=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'dep-img-1'),202);drain(app)
    j=data(write(c,'/containers',{'name':'cancel','image_id':image['resource_id'],'cpu_limit':1,'ram_mib':128,'disk_gib':2},'dep-container-1'),202)
    data(write(c,'/jobs/'+j['id']+'/cancel'))
    data(write(c,'/images/'+image['resource_id'],key='dep-delete-1',method='DELETE'),202);drain(app)
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==0
