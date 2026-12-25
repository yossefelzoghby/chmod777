import base64
import time
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from backend.main import create_app, Settings, COOKIE, CSRF_COOKIE
from backend.database.models import Base, User, Quota, AuthSession
from backend.security.crypto import PH, totp, digest
from sqlalchemy import select

ORIGIN='https://localhost:8443'
PW='Test-only-password-123!'
SECRET=base64.b32encode(b'01234567890123456789').decode()

@pytest.fixture
def setup():
    key=Fernet.generate_key().decode()
    app=create_app(Settings('sqlite://',ORIGIN,key,'test'))
    Base.metadata.create_all(app.state.engine)
    with app.state.sessions.begin() as s:
        admin=User(username='admin_test',password_hash=PH.hash(PW),role='admin',mfa_encrypted=Fernet(key.encode()).encrypt(SECRET.encode()).decode())
        s.add(admin);s.flush();s.add(Quota(user_id=admin.id)); admin_id=admin.id
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as client:
        yield app,client,admin_id
    app.state.engine.dispose()


def register(client,name='alice',**extra):
    return client.post('/api/v1/auth/register',json={'username':name,'password':PW,**extra})


def login(client,name='alice',**extra):
    return client.post('/api/v1/auth/login',json={'username':name,'password':PW,**extra})


def headers(client): return {'X-CSRF-Token':client.cookies.get(CSRF_COOKIE)}


def admin_login(client): return login(client,'admin_test',otp=totp(SECRET,int(time.time())//30))


def test_registration_and_quota(setup):
    app,c,_=setup
    r=register(c); assert r.status_code==201
    data=r.json()['data']; assert data['role']=='user' and 'password_hash' not in data
    with app.state.sessions() as s:
        u=s.get(User,data['id']); assert u.password_hash.startswith('$argon2id$')
        q=s.get(Quota,u.id); assert (q.vms,q.containers,q.ram_mib,q.disk_gib)==(3,5,16384,200)


def test_no_role_escalation(setup):
    _,c,_=setup
    assert register(c,role='admin').status_code==422


def test_login_cookie_and_rotation(setup):
    app,c,_=setup; register(c)
    r=login(c); assert r.status_code==200
    cookies=r.headers.get_list('set-cookie'); assert any('HttpOnly' in x and 'Secure' in x and 'SameSite=strict' in x for x in cookies if x.startswith(COOKIE+'='))
    old=c.cookies.get(COOKIE); assert login(c).status_code==200
    assert c.cookies.get(COOKIE)!=old
    with app.state.sessions() as s:
        row=s.scalar(select(AuthSession).where(AuthSession.token_hash==digest(old))); assert row.ended_at is not None


def test_csrf_and_logout(setup):
    _,c,_=setup; register(c);login(c)
    assert c.post('/api/v1/auth/logout').status_code==403
    assert c.post('/api/v1/auth/logout',headers=headers(c)).status_code==200
    assert c.get('/api/v1/auth/me').status_code==401


def test_origin(setup):
    _,c,_=setup
    assert c.post('/api/v1/auth/register',headers={'Origin':'https://evil.example'},json={'username':'alice','password':PW}).status_code==403


def test_rbac(setup):
    _,c,_=setup;register(c);login(c)
    assert c.get('/api/v1/admin/users').status_code==403
    assert c.get('/api/v1/admin/audit').status_code==403


def test_admin_mfa_and_list(setup):
    _,c,_=setup; register(c)
    assert login(c,'admin_test').status_code==401
    assert admin_login(c).status_code==200
    r=c.get('/api/v1/admin/users'); assert r.status_code==200 and len(r.json()['data'])==2
    assert 'password_hash' not in str(r.json())
    assert admin_login(c).status_code==401 # TOTP replay


def test_deactivate_revokes_and_audits(setup,monkeypatch):
    app,c,_=setup; user=register(c).json()['data']['id']; login(c)
    token=c.cookies.get(COOKIE)
    assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    r=c.post(f'/api/v1/admin/users/{user}/deactivate',headers=headers(c),json={'reason':'test deactivation','password':PW,'otp':totp(SECRET,t//30)})
    assert r.status_code==200 and r.json()['data']['status']=='inactive'
    assert c.get('/api/v1/admin/audit').json()['data'][0]['action']=='deactivate'
    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as other:
        other.cookies.set(COOKIE,token)
        assert other.get('/api/v1/auth/me').status_code==401
        assert login(other).status_code==401


def test_admin_self_protection(setup,monkeypatch):
    _,c,aid=setup; assert admin_login(c).status_code==200
    t=int(time.time())+30; monkeypatch.setattr('backend.main.now',lambda:t)
    r=c.post(f'/api/v1/admin/users/{aid}/deactivate',headers=headers(c),json={'reason':'test self lockout','password':PW,'otp':totp(SECRET,t//30)})
    assert r.status_code==409


def test_production_blocked():
    with pytest.raises(RuntimeError,match='not production ready'):
        create_app(Settings('postgresql://placeholder',ORIGIN,Fernet.generate_key().decode(),'production'))


def test_password_change_revokes(setup):
    _,c,_=setup;register(c);login(c)
    r=c.post('/api/v1/account/password',headers=headers(c),json={'old_password':PW,'new_password':'New-test-password-123!'})
    assert r.status_code==200 and c.get('/api/v1/auth/me').status_code==401
    assert login(c).status_code==401
    assert c.post('/api/v1/auth/login',json={'username':'alice','password':'New-test-password-123!'}).status_code==200


def test_idle_timeout(setup,monkeypatch):
    _,c,_=setup;register(c);login(c)
    t=int(time.time())+901; monkeypatch.setattr('backend.main.now',lambda:t)
    assert c.get('/api/v1/auth/me').status_code==401
