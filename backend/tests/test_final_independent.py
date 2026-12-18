import time
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from cryptography.fernet import Fernet
from backend.tests.test_auth import setup, register, login, admin_login, PW, SECRET, ORIGIN
from backend.tests.test_platform import data, write, drain, create
from backend.database.models import User, PasswordReset, Resource, Job, MockPricing
from backend.security.crypto import totp
from backend.security.container_secrets import resolve_environment
from backend.services.providers import mock_providers, OperationContext
from backend.main import create_app, Settings

def test_registration_verification_recovery_and_replay(setup):
    app,c,_=setup
    assert register(c,email='not-an-email').status_code==422
    info=data(register(c,email='Alice@Example.com'),201)
    assert info['email']=='alice@example.com' and not info['email_verified']
    assert register(c,'bob',email='alice@example.com').status_code==409
    assert c.post('/api/v1/auth/password-reset',json={'email':'alice@example.com'}).status_code==202
    assert 'alice@example.com' not in app.state.reset_delivery
    assert login(c).status_code==200
    r=write(c,'/account/email/verification')
    assert r.status_code==202
    token=app.state.reset_delivery[('verify','alice@example.com')]
    assert token not in r.text
    with app.state.sessions() as s:
        u=s.get(User,info['id']);assert u.email_verification_hash!=token and u.email_verified_at is None
    assert data(write(c,'/account/email/verification/confirm',{'token':token}))['email_verified']
    assert write(c,'/account/email/verification/confirm',{'token':token}).status_code==400
    assert c.post('/api/v1/auth/password-reset',json={'email':'alice@example.com'}).status_code==202
    reset=app.state.reset_delivery['alice@example.com']
    assert write(c,'/account/profile',{'email':'new@example.com'},method='PATCH').status_code==401
    changed=data(write(c,'/account/profile',{'email':'new@example.com','password':PW},method='PATCH'))
    assert changed['email']=='new@example.com' and not changed['email_verified']
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':reset,'new_password':'New-synthetic-password-1'}).status_code==400

def test_verified_reset_works_and_revokes_session(setup):
    app,c,_=setup
    register(c,email='alice@example.com');login(c)
    data(write(c,'/account/email/verification'),202)
    token=app.state.reset_delivery[('verify','alice@example.com')]
    data(write(c,'/account/email/verification/confirm',{'token':token}))
    assert c.post('/api/v1/auth/password-reset',json={'username':'alice'}).status_code==202
    reset=app.state.reset_delivery['alice@example.com']
    assert reset!=token
    new='New-synthetic-password-1'
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':reset,'new_password':new}).status_code==200
    assert c.get('/api/v1/auth/me').status_code==401
    assert c.post('/api/v1/auth/login',json={'username':'alice','password':new}).status_code==200

def test_expired_email_proof_and_verification_csrf(setup,monkeypatch):
    app,c,_=setup
    register(c,email='alice@example.com');login(c)
    assert c.post('/api/v1/account/email/verification').status_code==403
    data(write(c,'/account/email/verification'),202)
    token=app.state.reset_delivery[('verify','alice@example.com')]
    monkeypatch.setattr('backend.main.now',lambda:int(time.time())+901)
    # Keep authentication valid while independently testing the proof expiration.
    with app.state.sessions.begin() as s:
        user=s.scalar(select(User).where(User.username=='alice'))
        user.email_verification_expires_at=1
    monkeypatch.setattr('backend.main.now',lambda:int(time.time()))
    assert write(c,'/account/email/verification/confirm',{'token':token}).status_code==400

def test_admin_mfa_rotation_with_new_factor_proof(setup,monkeypatch):
    app,c,admin_id=setup;t=int(time.time())
    assert admin_login(c).status_code==200
    t+=30;monkeypatch.setattr('backend.main.now',lambda:t)
    start=data(write(c,'/account/mfa/enrollment',{'password':PW,'otp':totp(SECRET,t//30)}))
    secret=start['secret']
    assert secret!=SECRET
    with app.state.sessions() as s:
        u=s.get(User,admin_id)
        assert u.mfa_pending_encrypted!=secret and u.mfa_pending_session_id
    bad=('000001' if totp(secret,t//30)=='000000' else '000000')
    assert write(c,'/account/mfa/enrollment/confirm',{'password':PW,'new_otp':bad}).status_code==400
    assert data(write(c,'/account/mfa/enrollment/confirm',{'password':PW,'new_otp':totp(secret,t//30)}))['reauthentication_required']
    assert c.get('/api/v1/auth/me').status_code==401
    t+=30
    assert login(c,'admin_test',otp=totp(SECRET,t//30)).status_code==401
    assert login(c,'admin_test',otp=totp(secret,t//30)).status_code==200
    with app.state.sessions() as s:
        assert s.get(User,admin_id).mfa_pending_encrypted is None

@pytest.mark.parametrize('state,expected',[('running',1350),('paused',350),('stopped',100)])
def test_allocation_partial_hour_quote(setup,state,expected):
    app,c,_=setup;register(c);login(c)
    wallet=data(c.get('/api/v1/billing/wallet'))
    assert wallet['balance_milli']==1_000_000 and wallet['initial_credit_ct']==1000
    # 2 vCPU*1000, 2 GiB*250, 20 GiB*10 => 2700 mCT/hour.
    req={'resource_type':'vm','duration_seconds':1800,'state':state,'allocation':{'vcpu':2,'ram_mib':2048,'disk_gib':20}}
    q=data(write(c,'/billing/estimate',req))
    assert q['estimated_milli']==expected and not q['billable']
    assert q['duration_seconds']==1800 and q['pricing_version'].startswith('mock-allocation-v1:vm:')
    assert 'applicable_rates' in q
    assert data(c.get('/api/v1/billing/wallet'))==wallet

def test_pricing_version_and_validation(setup,monkeypatch):
    app,c,_=setup;register(c);login(c)
    req={'resource_type':'vm','hours':0.25,'allocation':{'vcpu':1,'ram_mib':1024,'disk_gib':10}}
    q=data(write(c,'/billing/estimate',req))
    assert q['duration_seconds']==900
    for change in ({'duration_seconds':900},{'hours':0},{'allocation':{'vcpu':1.5,'ram_mib':1024,'disk_gib':10}},{'allocation':{'vcpu':True,'ram_mib':1024,'disk_gib':10}}):
        assert write(c,'/billing/estimate',{**req,**change}).status_code==422
    assert admin_login(c).status_code==200
    t=int(time.time())+30;monkeypatch.setattr('backend.main.now',lambda:t)
    updated=data(write(c,'/admin/pricing/vm',{'rate_milli':500,'reason':'test pricing update','password':PW,'otp':totp(SECRET,t//30)},method='PATCH'))
    assert updated['pricing_version']!=q['pricing_version']
    assert write(c,'/billing/estimate',{**req,'pricing_version':q['pricing_version']}).status_code==409
    assert data(write(c,'/billing/estimate',req))['pricing_version']==updated['pricing_version']

def test_container_secret_envelope_owner_scope_and_idempotency(setup):
    import json
    app,c,_=setup;uid=data(register(c),201)['id'];login(c)
    img=data(write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},'secret-image-1'),202);drain(app)
    value='synthetic-credential-abc'
    cfg={'name':'secure','image_id':img['resource_id'],'cpu_limit':1,'ram_mib':128,'disk_gib':2,'environment':{'TOKEN':value}}
    j=data(write(c,'/containers',cfg,'secret-container-1'),202)
    assert data(write(c,'/containers',cfg,'secret-container-1'),202)['id']==j['id']
    assert write(c,'/containers',{**cfg,'environment':{'TOKEN':'other'}},'secret-container-1').status_code==409
    with app.state.sessions() as s:
        r=s.get(Resource,j['resource_id']); job=s.get(Job,j['id'])
        assert value not in json.dumps(r.config) and 'TOKEN' not in json.dumps(r.config)
        assert 'environment' not in r.config and 'environment_encrypted' in r.config
        assert job.operation_payload is None
        context=OperationContext(job.id,uid,r.id,'create',False,job.idempotency_key)
        assert resolve_environment(app.state.container_secret_key,context,r)==cfg['environment']
        wrong=OperationContext(job.id,'wrong',r.id,'create',False,job.idempotency_key)
        with pytest.raises(ValueError):resolve_environment(app.state.container_secret_key,wrong,r)
        with pytest.raises(Exception):resolve_environment(Fernet.generate_key().decode(),context,r)
    drain(app)
    for path in ['/containers/'+j['resource_id'],'/containers','/jobs/'+j['id'],'/billing/usage']:
        response=c.get('/api/v1'+path)
        assert value not in response.text and 'environment_encrypted' not in response.text

def test_api_refuses_real_compute_adapter_and_production():
    providers=mock_providers()
    providers.virtualization=SimpleNamespace(configure=lambda *args: pytest.fail('external mutation'))
    with pytest.raises(RuntimeError,match='worker-only'):
        create_app(Settings('sqlite://',ORIGIN,Fernet.generate_key().decode(),'test'),providers)
    with pytest.raises(RuntimeError,match='production'):
        create_app(Settings('postgresql://placeholder',ORIGIN,Fernet.generate_key().decode(),'production'))

def test_legacy_secret_migration_and_initial_balance(tmp_path,monkeypatch):
    import json
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine,text
    url='sqlite:///'+str(tmp_path/'legacy.sqlite')
    key=Fernet.generate_key().decode()
    monkeypatch.setenv('DATABASE_URL',url);monkeypatch.setenv('CONTAINER_SECRET_KEY',key)
    cfg=Config('backend/alembic.ini');command.upgrade(cfg,'0004_completion')
    engine=create_engine(url)
    try:
        with engine.begin() as c:
            c.execute(text("INSERT INTO users (id,username,password_hash,role,status,created_at,mfa_last_step) VALUES ('owner','legacy','synthetic','user','active',1,-1)"))
            c.execute(text("INSERT INTO mock_wallets (owner_id,balance_milli) VALUES ('owner',98750)"))
            c.execute(text("INSERT INTO resources (id,owner_id,name,kind,state,config,created_at) VALUES ('resource','owner','legacy','container','deleted',:cfg,1)"),{'cfg':json.dumps({'environment':{'DEMO':'synthetic-legacy'}})})
        command.upgrade(cfg,'head')
        with engine.connect() as c:
            row=c.execute(text("SELECT config FROM resources WHERE id='resource'")).scalar_one()
            assert 'synthetic-legacy' not in row and 'environment_encrypted' in row
            assert c.execute(text("SELECT balance_milli FROM mock_wallets WHERE owner_id='owner'")).scalar_one()==998750
        with pytest.raises(RuntimeError, match='protected container'):
            command.downgrade(cfg,'0004_completion')
    finally:engine.dispose()

def test_openapi_contract():
    app=create_app(Settings('sqlite://',ORIGIN,Fernet.generate_key().decode(),'test'))
    try:
        schema=app.openapi()
        estimate=schema['paths']['/api/v1/billing/estimate']['post']
        assert estimate['security']==[{'SessionCookie':[],'CsrfHeader':[]}]
        assert estimate['responses']['200']['content']['application/json']['schema']['$ref'].endswith('EstimateResponse')
        assert estimate['responses']['422']['content']['application/json']['schema']['$ref'].endswith('ErrorEnvelope')
        assert schema['paths']['/api/v1/auth/register']['post']['security']==[]
        assert 'email' in schema['components']['schemas']['Registration']['properties']
        assert schema['components']['schemas']['ContainerCreate']['properties']['environment']['writeOnly']
    finally: app.state.engine.dispose()


def test_mock_worker_entrypoint_rejects_wrong_identity_without_mfa_key(monkeypatch):
    from contextlib import nullcontext
    from backend.jobs import worker
    monkeypatch.setenv('DATABASE_URL','postgresql+psycopg://placeholder')
    monkeypatch.setenv('APP_MODE','development')
    monkeypatch.delenv('MFA_ENCRYPTION_KEY',raising=False)
    monkeypatch.delenv('CONTAINER_SECRET_KEY',raising=False)
    connection=SimpleNamespace(execute=lambda *args:SimpleNamespace(scalar_one=lambda:'chmod777_app'))
    engine=SimpleNamespace(connect=lambda:nullcontext(connection))
    monkeypatch.setattr('sqlalchemy.create_engine',lambda *args,**kwargs:engine)
    with pytest.raises(RuntimeError,match='chmod777_worker'):
        worker.main()
    monkeypatch.setenv('APP_MODE','production')
    with pytest.raises(RuntimeError,match='development worker'):
        worker.main()


def test_email_proof_expired_after_address_change(setup):
    app,c,_=setup
    register(c,email='first@example.com');login(c)
    data(write(c,'/account/email/verification'),202)
    token=app.state.reset_delivery[('verify','first@example.com')]
    data(write(c,'/account/profile',{'email':'second@example.com','password':PW},method='PATCH'))
    assert write(c,'/account/email/verification/confirm',{'token':token}).status_code==400
    data(write(c,'/account/email/verification'),202)
    second=app.state.reset_delivery[('verify','second@example.com')]
    assert data(write(c,'/account/email/verification/confirm',{'token':second}))['email_verified']
