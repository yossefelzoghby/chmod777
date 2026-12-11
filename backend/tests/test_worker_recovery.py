import time
import pytest
from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError
from backend.database.models import Job, JobEvent, Resource, MockRuntime, UsageEvent, Notification
from backend.jobs.worker import run_one, MAX_SYSTEM_STOP_ATTEMPTS
from backend.security.crypto import totp
from backend.tests.test_auth import setup, register, login, admin_login, PW, SECRET
from backend.tests.test_platform import create, data, write, drain

class Interrupted(BaseException):
    pass

@pytest.mark.parametrize('exception', [Interrupted(), OperationalError('private statement', {}, Exception('private database detail'))])
def test_interrupted_transaction_can_be_retried(setup, monkeypatch, exception):
    app,c,_ = setup
    register(c); login(c)
    j = data(create(c),202)
    provider = app.state.providers.virtualization
    original = provider.apply
    def interrupted(*args):
        original(*args)  # mutate and flush the mock runtime, then interrupt
        raise exception
    monkeypatch.setattr(provider,'apply',interrupted)
    with pytest.raises(type(exception)):
        run_one(app.state.sessions,app.state.providers)
    with app.state.sessions() as s:
        assert s.get(Job,j['id']).state == 'pending'
        assert s.get(Resource,j['resource_id']).state == 'creating'
        assert s.get(MockRuntime,j['resource_id']) is None
        assert s.scalar(select(func.count()).select_from(UsageEvent)) == 0
        assert s.scalar(select(func.count()).select_from(JobEvent).where(JobEvent.job_id==j['id'])) == 1
    monkeypatch.setattr(provider,'apply',original)
    drain(app)
    with app.state.sessions() as s:
        assert s.get(Job,j['id']).state == 'succeeded'
        assert s.get(MockRuntime,j['resource_id']).state == 'stopped'
        assert s.scalar(select(func.count()).select_from(UsageEvent)) == 1

@pytest.mark.parametrize('always_fail', [False, True])
def test_system_stop_retries_are_bounded(setup, monkeypatch, always_fail):
    app,c,_=setup
    owner=data(register(c),201)['id']; login(c)
    rid=data(create(c),202)['resource_id']; drain(app)
    data(write(c,'/vms/'+rid+'/start',key='start-recovery-1'),202); drain(app)
    assert admin_login(c).status_code == 200
    t=int(time.time())+30
    monkeypatch.setattr('backend.main.now',lambda:t)
    data(write(c,f'/admin/users/{owner}/deactivate',{'reason':'test stop recovery','password':PW,'otp':totp(SECRET,t//30)}))
    provider=app.state.providers.virtualization
    original=provider.apply
    attempts=[]
    def flaky(s,r,op):
        if op=='stop':
            attempts.append(op)
            if always_fail or len(attempts)<MAX_SYSTEM_STOP_ATTEMPTS:
                raise RuntimeError('private provider error')
        return original(s,r,op)
    monkeypatch.setattr(provider,'apply',flaky)
    drain(app)
    assert len(attempts)==MAX_SYSTEM_STOP_ATTEMPTS
    with app.state.sessions() as s:
        j=s.scalar(select(Job).where(Job.resource_id==rid,Job.system_action.is_(True)))
        assert j.state==('failed' if always_fail else 'succeeded')
        assert j.error==('provider_failed' if always_fail else None)
        assert s.get(Resource,rid).state==('running' if always_fail else 'stopped')
        assert s.get(MockRuntime,rid).state==('running' if always_fail else 'stopped')
        assert s.scalar(select(func.count()).select_from(Notification).where(Notification.job_id==j.id))==1
        assert s.scalar(select(func.count()).select_from(UsageEvent).where(UsageEvent.job_id==j.id))==(0 if always_fail else 1)
