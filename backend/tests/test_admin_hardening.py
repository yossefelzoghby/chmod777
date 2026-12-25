"""Admin visibility, denied-action audit, and credential lifecycle regressions."""
import time
from fastapi.testclient import TestClient
from sqlalchemy import select
from backend.database.models import Resource, AuditLog, PasswordReset
from backend.main import COOKIE
from backend.security.crypto import totp
from backend.tests.test_auth import setup, register, login, headers, admin_login, PW, SECRET, ORIGIN


def action_body(t, **overrides):
    return {'reason':'synthetic admin review', 'password':PW, 'otp':totp(SECRET,t//30), **overrides}


def test_admin_scoped_resource_inventory(setup):
    app,c,aid=setup
    a=register(c,'alice').json()['data']['id']
    b=register(c,'bob').json()['data']['id']
    with app.state.sessions.begin() as s:
        s.add_all([Resource(owner_id=a,kind='dockerfile',name='alice-file',state='stopped',config={'content':'private-content'}),Resource(owner_id=b,kind='dockerfile',name='bob-file',state='stopped',config={})])
    assert login(c,'alice').status_code==200
    path=f'/api/v1/admin/users/{a}/resources'
    assert c.get(path).status_code==403
    assert admin_login(c).status_code==200
    rows=c.get(path).json()['data']
    assert len(rows)==1 and rows[0]['name']=='alice-file'
    assert 'private-content' not in str(rows) and 'config' not in rows[0]
    assert c.get(path+'?offset=1&limit=1').json()['data']==[]
    assert c.get('/api/v1/admin/users?role=admin').json()['data'][0]['id']==aid
    data=c.get(f'/api/v1/admin/users/{a}').json()['data']
    assert data['dashboard_session_seconds']>=0 and data['dashboard_duration_billed'] is False
    assert c.get('/api/v1/admin/users?role=invalid').status_code==422


def test_denied_admin_action_audited(setup,monkeypatch):
    app,c,aid=setup
    a=register(c).json()['data']['id']
    assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    r=c.post(f'/api/v1/admin/users/{a}/deactivate',headers=headers(c),json=action_body(t,password='wrong-synthetic-password'))
    assert r.status_code==401
    with app.state.sessions() as s:
        row=s.scalar(select(AuditLog).where(AuditLog.request_id==r.headers['X-Request-ID']))
        assert (row.actor_id,row.target_id,row.action,row.result)==(aid,a,'deactivate','failed')
        assert 'wrong-synthetic-password' not in row.reason
    assert c.get(f'/api/v1/admin/users/{a}').json()['data']['status']=='active'


def test_reset_invalidated_on_password_change(setup):
    app,c,_=setup
    register(c); login(c)
    assert c.post('/api/v1/auth/password-reset',json={'username':'alice'}).status_code==202
    token=app.state.reset_delivery['alice']
    assert c.post('/api/v1/account/password',headers=headers(c),json={'old_password':PW,'new_password':'new-synthetic-password-123'}).status_code==200
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':token,'new_password':'other-synthetic-password-123'}).status_code==400
    with app.state.sessions() as s:
        assert s.scalar(select(PasswordReset)).used_at is not None


def test_reset_invalidated_on_deactivation_and_reactivation(setup,monkeypatch):
    app,c,_=setup
    a=register(c).json()['data']['id']
    c.post('/api/v1/auth/password-reset',json={'username':'alice'})
    token=app.state.reset_delivery['alice']
    assert admin_login(c).status_code==200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    assert c.post(f'/api/v1/admin/users/{a}/deactivate',headers=headers(c),json=action_body(t)).status_code==200
    t+=30
    assert c.post(f'/api/v1/admin/users/{a}/activate',headers=headers(c),json=action_body(t)).status_code==200
    assert c.post('/api/v1/auth/password-reset/confirm',json={'token':token,'new_password':'other-synthetic-password-123'}).status_code==400
