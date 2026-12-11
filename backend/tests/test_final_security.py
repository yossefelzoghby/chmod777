import base64
import time
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from backend.admin.recovery import recover
from backend.database.models import User, AuditLog, AuthSession, PasswordReset, UsageEvent
from backend.security.crypto import totp, verify_password, verify_totp
from backend.events.contract import serialize_usage
from backend.tests.test_auth import setup, register, login, admin_login, headers, PW, SECRET
from backend.tests.test_platform import create, drain, data


def test_offline_recovery_revokes_and_rotates(setup):
    app,c,aid=setup
    assert admin_login(c).status_code==200
    epoch=int(time.time())
    new_secret=base64.b32encode(b'98765432109876543210').decode()
    key=Fernet.generate_key().decode()
    with app.state.sessions.begin() as s:
        with pytest.raises(ValueError):
            recover(s,'admin_test',PW,new_secret,'invalid',key,'recovery test',epoch)
        recover(s,'admin_test','New-private-test-password',new_secret,totp(new_secret,epoch//30),key,'recovery test',epoch)
    assert c.get('/api/v1/auth/me').status_code==401
    with app.state.sessions() as s:
        u=s.get(User,aid)
        assert verify_password(u.password_hash,'New-private-test-password')
        assert not verify_password(u.password_hash,PW)
        assert not verify_totp(u,totp(new_secret,epoch//30),key,epoch)
        assert verify_totp(u,totp(new_secret,epoch//30+1),key,epoch+30)
        assert s.scalar(select(AuthSession).where(AuthSession.user_id==aid)).ended_at is not None
        assert s.scalar(select(AuditLog).where(AuditLog.action=='offline_mfa_recovery')).result=='succeeded'


def test_admin_reset_is_scoped_and_no_token_leaked(setup,monkeypatch):
    app,c,aid=setup
    uid=register(c).json()['data']['id']; login(c)
    path=f'/api/v1/admin/users/{uid}/reset-password'
    assert c.post(path,headers=headers(c),json={'reason':'verified reset','password':PW,'otp':'000000','confirm':True}).status_code==403
    assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    body={'reason':'verified reset','password':PW,'otp':totp(SECRET,t//30),'confirm':True}
    r=c.post(path,headers=headers(c),json=body)
    assert r.status_code==202
    token=app.state.reset_delivery['alice']; assert token not in r.text
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':token,'new_password':'New-synthetic-password-123'}).status_code==200
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':token,'new_password':'New-synthetic-password-123'}).status_code==400
    with app.state.sessions() as s:
        assert s.scalar(select(AuditLog).where(AuditLog.action=='reset_password')).result=='succeeded'
        assert s.scalar(select(AuthSession).where(AuthSession.user_id==uid)).ended_at is not None


def test_admin_reset_fails_closed_without_delivery(setup,monkeypatch):
    app,c,_=setup
    uid=register(c).json()['data']['id']
    assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    app.state.reset_delivery=None
    r=c.post(f'/api/v1/admin/users/{uid}/reset-password',headers=headers(c),json={'reason':'test','password':PW,'otp':totp(SECRET,t//30),'confirm':True})
    assert r.status_code==503
    with app.state.sessions() as s: assert s.scalar(select(PasswordReset)) is None


def test_body_limit(setup):
    _,c,_=setup
    r=c.post('/api/v1/auth/register',content=b'x'*262145,headers={'Content-Type':'application/json'})
    assert r.status_code==413 and r.json()['error']['code']=='body_too_large'
    assert register(c).status_code==201


def test_usage_contract(setup):
    app,c,_=setup;register(c);login(c);j=data(create(c),202);drain(app)
    with app.state.sessions() as s:
        event=s.scalar(select(UsageEvent).where(UsageEvent.job_id==j['id']))
        result=serialize_usage(event)
        assert result['event_id']==event.id and result['reconciliation']['job_id']==j['id']
        assert result['occurred_at'].endswith('+00:00') and result['allocation']['ram_mib']==2048
        assert 'password' not in str(result) and 'engine_ref' not in result


def test_offline_reset_private_delivery(setup):
    from backend.admin.reset_user import issue
    from backend.security.crypto import digest
    app,c,aid=setup
    uid=register(c).json()['data']['id']; login(c)
    epoch=int(time.time()); key=Fernet.generate_key().decode()
    with app.state.sessions.begin() as s:
        s.get(User,aid).mfa_encrypted=Fernet(key.encode()).encrypt(SECRET.encode()).decode()
    with app.state.sessions.begin() as s:
        with pytest.raises(ValueError):
            issue(s,'admin_test','wrong-password','000000','alice','test',key,epoch)
        token=issue(s,'admin_test',PW,totp(SECRET,epoch//30),'alice','verified test user',key,epoch)
    assert c.get('/api/v1/auth/me').status_code==401
    with app.state.sessions() as s:
        row=s.scalar(select(PasswordReset).where(PasswordReset.user_id==uid))
        assert row.token_hash==digest(token) and row.token_hash!=token
        assert s.scalar(select(AuditLog).where(AuditLog.action=='offline_user_reset')).actor_id==aid
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':token,'new_password':'New-private-test-password'}).status_code==200
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':token,'new_password':'New-private-test-password'}).status_code==400


def test_mock_cleanup_requires_deleted_user_and_confirmation(setup,monkeypatch):
    from backend.database.models import Resource
    app,c,_=setup
    uid=register(c).json()['data']['id']; login(c)
    rid=data(create(c),202)['resource_id'];drain(app)
    with app.state.sessions.begin() as s:
        r=Resource(owner_id=uid,kind='dockerfile',name='retained',state='stopped',config={'content':'FROM alpine'})
        s.add(r);s.flush();file_id=r.id
    assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    def body(confirm=True): return {'reason':'synthetic cleanup','password':PW,'otp':totp(SECRET,t//30),'confirm':confirm}
    path=f'/api/v1/admin/users/{uid}'
    assert c.post(path+'/cleanup',headers=headers(c),json=body()).status_code==409
    assert c.post(path+'/deactivate',headers=headers(c),json=body()).status_code==200
    t+=30
    assert c.post(path+'/soft-delete',headers=headers(c),json=body()).status_code==200
    t+=30
    assert c.post(path+'/cleanup',headers=headers(c),json=body(False)).status_code==409
    response=c.post(path+'/cleanup',headers=headers(c),json=body())
    assert response.status_code==202 and len(response.json()['data']['job_ids'])==1
    drain(app)
    t+=30
    response=c.post(path+'/cleanup',headers=headers(c),json=body())
    assert response.status_code==202 and response.json()['data']['job_ids']==[]
    with app.state.sessions() as s:
        assert s.get(Resource,rid).state=='deleted'
        assert s.get(Resource,file_id).state=='stopped'
        assert s.get(User,uid).status=='deleted'
