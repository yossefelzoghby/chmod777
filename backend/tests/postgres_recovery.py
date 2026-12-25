"""PostgreSQL mock crash/rollback smoke using separate app and worker roles."""
from secrets import token_hex,token_urlsafe
from cryptography.fernet import Fernet
from sqlalchemy import create_engine,text,select,func
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from backend.main import Settings,create_app,CSRF_COOKIE
from backend.database.models import Job,Resource,UsageEvent,MockRuntime
from backend.jobs.worker import run_one
from backend.tests.postgres_smoke import database_url,expect,ORIGIN,PREFIX

class Interrupted(BaseException): pass

def require(value,label):
    if not value: raise RuntimeError(label)
    print('PASS: '+label,flush=True)

def run():
    app=create_app(Settings(database_url('chmod777_app').render_as_string(hide_password=False),ORIGIN,Fernet.generate_key().decode(),'development'))
    engine=create_engine(database_url('chmod777_worker'),hide_parameters=True,pool_pre_ping=True)
    factory=sessionmaker(engine,expire_on_commit=False)
    try:
        with engine.connect() as con:
            require(tuple(con.execute(text('SELECT current_user,current_database()')).one())==('chmod777_worker','chmod777_dev'),'Correct recovery worker identity')
            require(con.execute(text("SELECT count(*) FROM jobs WHERE state IN ('pending','running')")).scalar_one()==0,'No unfinished jobs before recovery drill')
        tag=token_hex(5); credentials={'username':'pg_recover_'+tag,'password':'Synthetic-'+token_urlsafe(24)}
        with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as c:
            expect(c.post(PREFIX+'/auth/register',json=credentials),201,'Register synthetic recovery user')
            expect(c.post(PREFIX+'/auth/login',json=credentials),200,'Login recovery user')
            def headers(op): return {'X-CSRF-Token':c.cookies.get(CSRF_COOKIE),'Idempotency-Key':tag+'-'+op}
            j=expect(c.post(PREFIX+'/vms',json={'name':'recovery','os':'ubuntu-24.04','vcpu':1,'ram_mib':1024,'disk_gib':10,'hostname':'recovery'},headers=headers('create')),202,'Queue recovery VM')
            rid,jid=j['resource_id'],j['job_id']
            provider=app.state.providers.virtualization; original=provider.apply
            def interrupt(*args):
                original(*args)
                raise Interrupted()
            provider.apply=interrupt
            try:
                try: run_one(factory,app.state.providers)
                except Interrupted: pass
                else: raise RuntimeError('Expected injected interruption')
            finally: provider.apply=original
            with factory() as s:
                require(s.get(Job,jid).state=='pending' and s.get(Resource,rid).state=='creating','Interrupted transaction rolls back to pending')
                require(s.get(MockRuntime,rid) is None,'Interrupted mock runtime not persisted')
                require(s.scalar(select(func.count()).select_from(UsageEvent).where(UsageEvent.job_id==jid))==0,'Interrupted transaction emits no usage event')
            require(run_one(factory,app.state.providers),'Retry picked up job')
            with factory() as s:
                require(s.get(Job,jid).state=='succeeded' and s.get(MockRuntime,rid).state=='stopped','Retry successfully provisions mock resource')
                require(s.scalar(select(func.count()).select_from(UsageEvent).where(UsageEvent.job_id==jid))==1,'Exactly one successful usage event')
            deletion=expect(c.delete(PREFIX+'/vms/'+rid,headers=headers('delete')),202,'Queue cleanup of synthetic VM')
            require(run_one(factory,app.state.providers),'Worker picked up cleanup')
            require(expect(c.get(PREFIX+'/jobs/'+deletion['job_id']),200,'Read cleanup job')['state']=='succeeded','Synthetic VM cleanup succeeded')
            expect(c.post(PREFIX+'/auth/logout',headers=headers('logout')),200,'Logout recovery user')
        print('POSTGRESQL RECOVERY TEST PASSED (injected mock interruption)')
    finally:
        engine.dispose();app.state.engine.dispose()

if __name__=='__main__': run()
