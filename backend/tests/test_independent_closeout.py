"""Regression coverage for all remaining independent review gates."""
import time
import socket
from contextlib import contextmanager
from uuid import uuid4
from sqlalchemy import select,func
from backend.database.models import *
from backend.security.crypto import digest,totp
from backend.tests.test_auth import setup, register, login, admin_login, PW, SECRET
from backend.tests.test_platform import data,write,create,drain
from backend.jobs.maintenance import tick,TOKEN_RETENTION_SECONDS
from backend.services.retention import RETENTION_SECONDS
from backend.services.health import beat
from backend.services.reset_delivery import LocalSMTPDelivery
from backend.dev_mail import Inbox,server
import pytest
from jsonschema import Draft202012Validator

def contract(app,r,method,path):
    schema=app.openapi()
    operation=schema['paths']['/api/v1'+path][method.lower()]
    response=operation['responses'].get(str(r.status_code),operation['responses']['default'])
    shape=response['content']['application/json']['schema']
    Draft202012Validator({'components':schema['components'],**shape}).validate(r.json())
    return r

@pytest.mark.parametrize('route',['patch','disk','configure'])
@pytest.mark.parametrize('outcome',['success','cancel','failure'])
def test_configure_all_paths(setup,monkeypatch,route,outcome):
    app,c,_=setup;register(c);login(c)
    rid=data(create(c),202)['resource_id'];drain(app)
    p='/vms/'+rid
    if route=='patch': path,method,body=p,'PATCH',{'disk_gib':30,'name':'new-name'}
    elif route=='disk':path,method,body=p+'/disk/expand','POST',{'disk_gib':30}
    else:path,method,body=p+'/configure','POST',{'disk_gib':30}
    assert write(c,path,body,method=method).status_code==422
    orig=app.state.providers.virtualization.configure;calls=[]
    def observe(*args):
        calls.append(True)
        if outcome=='failure':raise ValueError('synthetic provider failure')
        return orig(*args)
    monkeypatch.setattr(app.state.providers.virtualization,'configure',observe)
    key='closeout-resize-1'
    j=data(contract(app,write(c,path,body,key,method),method,'/vms/{rid}'+('' if route=='patch' else '/disk/expand' if route=='disk' else '/configure')),202)
    assert data(write(c,path,body,key,method),202)['id']==j['id']
    assert data(write(c,p+'/configure',body,key),202)['id']==j['id']
    assert write(c,path,{**body,'disk_gib':31},key,method).status_code==409
    assert data(c.get('/api/v1'+p))['config']['disk_gib']==20 and not calls
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==30
    assert write(c,p,{'name':'blocked'},method='PATCH').status_code==409
    if outcome=='cancel':data(write(c,'/jobs/'+j['id']+'/cancel'))
    drain(app)
    assert len(calls)==(0 if outcome=='cancel' else 1)
    expected=30 if outcome=='success' else 20
    resource=data(c.get('/api/v1'+p))
    assert resource['config']['disk_gib']==expected
    assert resource['name']==('new-name' if outcome=='success' and route=='patch' else 'demo')
    assert data(c.get('/api/v1/metrics'))['allocated']['disk_gib']==expected
    with app.state.sessions() as s:
        assert s.get(VMDisk,rid).size_gib==expected
        assert (s.scalar(select(UsageEvent).where(UsageEvent.job_id==j['id'])) is not None)==(outcome=='success')
    assert data(contract(app,write(c,p,{'name':'lightweight'},method='PATCH'),'PATCH','/vms/{rid}'))['name']=='lightweight'
    assert len(calls)==(0 if outcome=='cancel' else 1)

def seed_history(factory,owner,rid,auth_id,other,other_rid,other_auth,n=123):
    """Synthetic equal-timestamp records exercise deterministic tie-breaking."""
    t=now()-1000
    with factory.begin() as s:
        for uid,resource,auth,count in [(owner,rid,auth_id,n),(other,other_rid,other_auth,3)]:
            for i in range(count):
                j=Job(owner_id=uid,resource_id=resource,operation='start',state='succeeded',idempotency_key='history-'+uuid4().hex,fingerprint='0'*64,created_at=t,finished_at=t)
                s.add(j);s.flush()
                s.add_all([UsageEvent(owner_id=uid,resource_id=resource,resource_type='vm',event_type='start',state_before='stopped',state_after='running',allocation={'vcpu':1,'ram_mib':1024,'disk_gib':10},job_id=j.id,occurred_at=t),
                    RemoteSession(owner_id=uid,resource_id=resource,auth_session_id=auth,method='ssh',ticket_hash=digest(uuid4().hex),expires_at=t,revoked_at=t,ended_at=t,duration_seconds=0,disconnect_reason='ticket_expired'),
                    Notification(owner_id=uid,code='synthetic_history',job_id=j.id,created_at=t),
                    MockDebit(owner_id=uid,amount_milli=1,created_at=t)])
                s.add(SecurityEvent(request_id=str(uuid4()),code='synthetic_history',actor_id=uid,timestamp=t))
        # Merged ledger includes both credit and debit rows, not two independently capped result sets.
        for i in range(10):
            s.add(MockCredit(owner_id=owner,actor_id=owner,amount_milli=1,reason='synthetic',created_at=t,request_id=str(uuid4()),idempotency_key=uuid4().hex))

def history_check(app,c,owner,other,other_rid,rid):
    prefix='/api/v1'
    paths=['/sessions','/notifications','/activity','/vms/'+rid+'/usage','/billing/transactions','/billing/usage']
    for path in paths:
        def records(r):
            d=data(r);return d['records'] if isinstance(d,dict) else d
        first=c.get(prefix+path+'?limit=100');second=c.get(prefix+path+'?offset=100&limit=100')
        a,b=records(first),records(second)
        assert len(a)==100 and len(b)>=23 and first.json()['pagination']['next_offset']==100
        assert second.json()['pagination']['has_more'] is False
        ids=lambda rows:{x.get('id',x.get('event_id')) for x in rows}
        assert not ids(a)&ids(b)
        assert records(c.get(prefix+path+'?limit=100'))==a
        assert c.get(prefix+path+'?limit=101').status_code==422
        assert c.get(prefix+path+'?offset=-1').status_code==422
        assert all(x.get('owner_id',owner)==owner for x in a+b)
        assert all(x.get('resource_id',rid)!=other_rid for x in a+b)
        contract(app,first,'GET','/vms/{rid}/usage' if path.startswith('/vms/') else path)
    assert c.get(prefix+'/vms/'+other_rid+'/usage').status_code==404
    assert c.get(prefix+'/admin/security').status_code==403

def test_history_pagination_and_tenants(setup):
    app,c,_=setup
    uid=data(register(c),201)['id'];login(c);rid=data(create(c),202)['resource_id'];drain(app)
    other=data(register(c,'bob'),201)['id'];login(c,'bob');other_rid=data(create(c),202)['resource_id'];drain(app)
    with app.state.sessions() as s:
        auth=s.scalar(select(AuthSession.id).where(AuthSession.user_id==uid))
        other_auth=s.scalar(select(AuthSession.id).where(AuthSession.user_id==other))
    seed_history(app.state.sessions,uid,rid,auth,other,other_rid,other_auth)
    login(c)
    history_check(app,c,uid,other,other_rid,rid)
    assert admin_login(c).status_code==200
    first=c.get('/api/v1/admin/security?limit=100');second=c.get('/api/v1/admin/security?limit=100&offset=100')
    assert len(data(first))==100 and len(data(second))>=26
    assert not {x['request_id'] for x in data(first)}&{x['request_id'] for x in data(second)}
    contract(app,second,'GET','/admin/security')

def seed_expiration(factory,owner,rid,t):
    with factory.begin() as s:
        expired=AuthSession(user_id=owner,token_hash=digest(uuid4().hex),csrf_hash=digest(uuid4().hex),started_at=t-2000,last_activity=t-1000)
        active=AuthSession(user_id=owner,token_hash=digest(uuid4().hex),csrf_hash=digest(uuid4().hex),started_at=t-600,last_activity=t-10)
        s.add_all([expired,active]);s.flush()
        rows=[
            RemoteSession(owner_id=owner,resource_id=rid,auth_session_id=expired.id,method='ssh',ticket_hash=digest(uuid4().hex),expires_at=t-490,consumed_at=t-500,started_at=t-500,last_activity=t-105),
            RemoteSession(owner_id=owner,resource_id=rid,auth_session_id=active.id,method='ssh',ticket_hash=digest(uuid4().hex),expires_at=t-300,consumed_at=t-350,started_at=t-350,last_activity=t-200),
            RemoteSession(owner_id=owner,resource_id=rid,auth_session_id=active.id,method='ssh',ticket_hash=digest(uuid4().hex),expires_at=t-20),
        ]
        s.add_all(rows)
        u=s.get(User,owner);u.email_verification_hash=digest(uuid4().hex);u.email_verification_expires_at=t-TOKEN_RETENTION_SECONDS-1
        old=PasswordReset(user_id=owner,token_hash=digest(uuid4().hex),expires_at=t-TOKEN_RETENTION_SECONDS-1)
        new=PasswordReset(user_id=owner,token_hash=digest(uuid4().hex),expires_at=t-1)
        bucket_key=digest(uuid4().hex)
        s.add_all([old,new,RateBucket(key=bucket_key,window=t//60-1441,attempts=2),RateBucket(key=bucket_key,window=t//60,attempts=1)]);s.flush()
        return expired.id,active.id,[r.id for r in rows],old.id,new.id,bucket_key

def expiration_check(factory,owner,rid,t):
    aid,active,ids,old,new,bkey=seed_expiration(factory,owner,rid,t)
    first=tick(factory,t)
    assert first['auth']>=1 and first['remote']>=3 and first['reset']>=1
    with factory() as s:
        assert s.get(AuthSession,aid).ended_at==t-100 and s.get(AuthSession,active).ended_at is None
        records=[s.get(RemoteSession,x) for x in ids]
        assert [(r.disconnect_reason,r.duration_seconds) for r in records]==[('auth_session_expired',400),('idle_timeout',270),('ticket_expired',0)]
        assert s.get(PasswordReset,old) is None and s.get(PasswordReset,new) is not None
        assert s.get(User,owner).email_verification_hash is None
        assert s.get(RateBucket,(bkey,t//60-1441)) is None and s.get(RateBucket,(bkey,t//60)) is not None
    assert all(x==0 for x in tick(factory,t).values())

def test_independent_maintenance_without_requests(setup):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c);rid=data(create(c),202)['resource_id'];drain(app)
    with app.state.sessions() as s:count=s.scalar(select(func.count()).select_from(UsageEvent))
    expiration_check(app.state.sessions,uid,rid,now())
    with app.state.sessions() as s:assert s.scalar(select(func.count()).select_from(UsageEvent))==count

@contextmanager
def mailbox(monkeypatch=None):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    inbox=Inbox();smtp=server(inbox,port);smtp.start()
    try:yield inbox,port
    finally:smtp.stop()

def mail_token(inbox):
    return inbox.snapshot()[-1].get_body(preferencelist=('plain',)).get_content().split('Token: ',1)[1].splitlines()[0]

def test_local_smtp_delivery_expiry_reuse_and_failure(setup,monkeypatch,caplog):
    app,c,_=setup
    with mailbox() as (inbox,port):
        monkeypatch.setenv('DEV_EMAIL_MODE','local_smtp');monkeypatch.setenv('DEV_SMTP_PORT',str(port))
        app.state.reset_delivery=LocalSMTPDelivery.from_env()
        uid=data(register(c,email='alice@example.com'),201)['id'];login(c)
        r=write(c,'/account/email/verification');data(r,202);verify=mail_token(inbox)
        assert verify not in r.text and verify not in caplog.text
        with app.state.sessions.begin() as s:s.get(User,uid).email_verification_expires_at=now()-1
        assert write(c,'/account/email/verification/confirm',{'token':verify}).status_code==400
        data(write(c,'/account/email/verification'),202);verify=mail_token(inbox)
        assert data(write(c,'/account/email/verification/confirm',{'token':verify}))['email_verified']
        assert write(c,'/account/email/verification/confirm',{'token':verify}).status_code==400
        r=c.post('/api/v1/auth/password-reset',json={'email':'alice@example.com'});data(r,202);reset=mail_token(inbox)
        assert reset not in r.text and reset not in caplog.text
        with app.state.sessions.begin() as s:s.scalar(select(PasswordReset).where(PasswordReset.token_hash==digest(reset))).expires_at=now()-1
        body={'token':reset,'new_password':'New-synthetic-1234!'}
        assert c.post('/api/v1/auth/password-reset/confirm',json=body).status_code==400
        # Failed delivery stays generic and invalidates the new token.
        inbox.fail=True
        data(c.post('/api/v1/auth/password-reset',json={'email':'alice@example.com'}),202)
        with app.state.sessions() as s:
            assert not list(s.scalars(select(PasswordReset).where(PasswordReset.user_id==uid,PasswordReset.used_at.is_(None))))
        inbox.fail=False
        data(c.post('/api/v1/auth/password-reset',json={'email':'alice@example.com'}),202);reset=mail_token(inbox)
        data(c.post('/api/v1/auth/password-reset/confirm',json={**body,'token':reset}))
        assert c.post('/api/v1/auth/password-reset/confirm',json={**body,'token':reset}).status_code==400
        assert admin_login(c).status_code==200
        t=now()+30;monkeypatch.setattr('backend.main.now',lambda:t)
        admin_body={'password':PW,'otp':totp(SECRET,t//30),'reason':'synthetic reset','confirm':True}
        r=write(c,'/admin/users/'+uid+'/reset-password',admin_body);data(r,202);reset=mail_token(inbox)
        assert reset not in r.text and reset not in caplog.text
        data(c.post('/api/v1/auth/password-reset/confirm',json={**body,'token':reset}))
        t+=30;inbox.fail=True
        assert write(c,'/admin/users/'+uid+'/reset-password',{**admin_body,'otp':totp(SECRET,t//30)}).status_code==503
        with app.state.sessions() as s:
            assert s.scalar(select(AuditLog).where(AuditLog.target_id==uid,AuditLog.action=='reset_password',AuditLog.result=='failed'))
            assert not list(s.scalars(select(PasswordReset).where(PasswordReset.user_id==uid,PasswordReset.used_at.is_(None))))

def test_anonymization_retains_references_and_admin_protection(setup,monkeypatch):
    app,c,admin_id=setup;uid=data(register(c,email='alice@example.com'),201)['id'];login(c)
    rid=data(create(c),202)['resource_id'];drain(app)
    assert write(c,'/admin/users/'+uid+'/anonymize',{}).status_code in (403,422)
    assert admin_login(c).status_code==200
    t=now()+30;monkeypatch.setattr('backend.main.now',lambda:t)
    def action(path):
        nonlocal t
        t+=30
        return write(c,path,{'password':PW,'otp':totp(SECRET,t//30),'reason':'synthetic retention','confirm':True})
    assert action('/admin/users/'+admin_id+'/anonymize').status_code==409
    data(action('/admin/users/'+uid+'/deactivate'))
    data(action('/admin/users/'+uid+'/soft-delete'))
    assert action('/admin/users/'+uid+'/anonymize').status_code==409
    with app.state.sessions.begin() as s:
        s.get(User,uid).deleted_at=t-RETENTION_SECONDS-1
        s.add(MockDebit(owner_id=uid,amount_milli=42))
    result=data(action('/admin/users/'+uid+'/anonymize'))
    assert result['history_preserved'] and not result['replayed']
    assert data(action('/admin/users/'+uid+'/anonymize'))['replayed']
    with app.state.sessions() as s:
        u=s.get(User,uid);assert u.email is None and u.username.startswith('~deleted-') and u.password_hash=='!anonymized'
        assert s.get(Resource,rid).owner_id==uid and s.get(MockWallet,uid)
        assert s.scalar(select(MockDebit).where(MockDebit.owner_id==uid)).amount_milli==42
        assert s.scalar(select(UsageEvent).where(UsageEvent.owner_id==uid))
        assert s.scalar(select(AuditLog).where(AuditLog.target_id==uid,AuditLog.action=='account_anonymize',AuditLog.result=='succeeded'))
    assert login(c).status_code==401

def test_health_restricted_and_all_success_models(setup):
    app,c,_=setup;register(c);login(c)
    assert c.get('/api/v1/admin/health').status_code==403
    assert admin_login(c).status_code==200
    assert data(c.get('/api/v1/admin/health'))['worker']=='unseen'
    wid=str(uuid4());beat(app.state.sessions,wid,now()-100)
    assert data(c.get('/api/v1/admin/health'))['worker']=='stale'
    beat(app.state.sessions,wid)
    assert data(contract(app,c.get('/api/v1/admin/health'),'GET','/admin/health'))['worker']=='healthy'
    schema=app.openapi()
    for path,ops in schema['paths'].items():
        for method,op in ops.items():
            for code,response in op['responses'].items():
                if code.startswith('2'):
                    shape=response['content']['application/json']['schema']
                    assert '$ref' in shape or 'anyOf' in shape or 'oneOf' in shape,(path,method,code,shape)

@pytest.mark.parametrize('failure',['account_inactive','payload_tampered','balance_changed'])
def test_worker_rechecks_config_policy(setup,failure):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    rid=data(create(c),202)['resource_id'];drain(app)
    j=data(write(c,'/vms/'+rid+'/configure',{'disk_gib':30},'recheck-hardware-1'),202)
    with app.state.sessions.begin() as s:
        if failure=='account_inactive':s.get(User,uid).status='inactive'
        elif failure=='payload_tampered':s.get(Job,j['id']).operation_payload={'disk_gib':30,'name':'tampered'}
        else:s.get(MockWallet,uid).balance_milli=0
    drain(app)
    with app.state.sessions() as s:
        job=s.get(Job,j['id']);assert job.state in {'cancelled','failed'}
        assert s.get(Resource,rid).config['disk_gib']==20
        assert s.get(Reservation,rid).allocation['disk_gib']==20
        assert s.scalar(select(UsageEvent).where(UsageEvent.job_id==j['id'])) is None

def test_smtp_verification_failure_and_loopback_restrictions(setup,caplog):
    app,c,_=setup
    with pytest.raises(RuntimeError):LocalSMTPDelivery('1.2.3.4',1025)
    with mailbox() as (inbox,port):
        app.state.reset_delivery=LocalSMTPDelivery(port=port)
        uid=data(register(c,email='alice@example.com'),201)['id'];login(c)
        inbox.fail=True
        r=write(c,'/account/email/verification');assert r.status_code==503
        assert not inbox.snapshot()
        with app.state.sessions() as s:
            u=s.get(User,uid);assert u.email_verification_hash is None and u.email_verification_expires_at is None
            assert s.scalar(select(SecurityEvent).where(SecurityEvent.actor_id==uid,SecurityEvent.code=='verification_delivery_failed'))
        with pytest.raises(RuntimeError,match='Synthetic recipient'):app.state.reset_delivery.deliver(uid,'real@invalid.example','synthetic-test-token',900)
        assert 'synthetic-test-token' not in caplog.text

def test_admin_profile_and_password_audit(setup,monkeypatch):
    app,c,aid=setup;assert admin_login(c).status_code==200
    t=now()+30;monkeypatch.setattr('backend.main.now',lambda:t)
    assert write(c,'/account/profile',{'username':'other-admin'},method='PATCH').status_code==401
    data(write(c,'/account/profile',{'username':'other-admin','password':PW,'otp':totp(SECRET,t//30)},method='PATCH'))
    t+=30
    data(write(c,'/account/password',{'old_password':PW,'new_password':'Synthetic-new-admin-123!','otp':totp(SECRET,t//30)}))
    with app.state.sessions() as s:
        result={(x.action,x.result) for x in s.scalars(select(AuditLog).where(AuditLog.actor_id==aid))}
        assert {('admin_profile_change','failed'),('admin_profile_change','succeeded'),('admin_password_change','succeeded')}<=result

def test_checked_in_openapi_matches_runtime(setup):
    from pathlib import Path
    import yaml
    app,_,_=setup
    assert yaml.safe_load(Path('contracts/openapi.yaml').read_text(encoding='utf-8'))==app.openapi()

def test_legacy_resource_and_usage_response_compatibility(setup):
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    # Pre-0003 synthetic image rows did not carry a measured size, and containers lacked optional settings.
    with app.state.sessions.begin() as s:
        image=Resource(owner_id=uid,name='legacy-image',kind='image',state='stopped',config={'reference':'docker.io/library/alpine:old'})
        s.add(image);s.flush()
        ct=Resource(owner_id=uid,name='legacy-container',kind='container',state='stopped',config={'image_id':image.id,'cpu_limit':1,'ram_mib':128,'disk_gib':2})
        j=Job(owner_id=uid,resource_id=image.id,operation='pull',state='succeeded',idempotency_key='legacy-image',fingerprint='0'*64)
        s.add_all([ct,j]);s.flush()
        s.add(UsageEvent(owner_id=uid,resource_id=image.id,resource_type='image',event_type='pull',state_before='creating',state_after='stopped',allocation={},job_id=j.id))
        iid,cid=image.id,ct.id
    assert data(c.get('/api/v1/images/'+iid))['config']=={'reference':'docker.io/library/alpine:old'}
    assert data(c.get('/api/v1/containers/'+cid))['config']['image_id']==iid
    history=data(contract(app,c.get('/api/v1/billing/usage'),'GET','/billing/usage'))
    assert history['records'][0]['allocation']=={}
