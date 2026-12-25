"""Concurrent quota/idempotency and mock worker integration on chmod777_dev.
Run from repository root. Use only an idle development database.
Synthetic accounts and audit/event history are retained. Resources are soft-deleted
on success. If a check fails, inspect the synthetic user's jobs before retrying.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from secrets import token_hex, token_urlsafe
from sys import exit
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from backend.main import create_app, Settings, CSRF_COOKIE
from backend.jobs.worker import run_one
from backend.tests.postgres_smoke import database_url, expect, ORIGIN, PREFIX


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run():
    app_url = database_url('chmod777_app')
    worker_url = database_url('chmod777_worker')
    app = create_app(Settings(app_url.render_as_string(hide_password=False), ORIGIN,
                              Fernet.generate_key().decode(), 'development'))
    worker = create_engine(worker_url, pool_pre_ping=True, hide_parameters=True)
    factory = sessionmaker(worker, expire_on_commit=False)
    try:
        with worker.connect() as conn:
            require(tuple(conn.execute(text('SELECT current_user, current_database()')).one()) == ('chmod777_worker','chmod777_dev'), 'Unexpected worker identity')
            require(conn.execute(text("SELECT count(*) FROM jobs WHERE state IN ('pending','running')")).scalar_one()==0, 'Existing unfinished jobs; use an idle development database')
        with app.state.engine.connect() as conn:
            require(tuple(conn.execute(text('SELECT current_user, current_database()')).one()) == ('chmod777_app','chmod777_dev'), 'Unexpected app identity')
        tag = token_hex(5)
        creds = {'username':'pg_race_'+tag, 'password':'Synthetic-'+token_urlsafe(24)}
        with TestClient(app, base_url=ORIGIN, headers={'Origin':ORIGIN}) as c:
            uid = expect(c.post(PREFIX+'/auth/register',json=creds),201,'Register '+creds['username'])['id']
            expect(c.post(PREFIX+'/auth/login',json=creds),200,'Login synthetic user')
            csrf = c.cookies.get(CSRF_COOKIE)
            cookies = dict(c.cookies)
            vm = {'name':'race-vm','os':'ubuntu-24.04','vcpu':1,'ram_mib':1024,'disk_gib':10,'hostname':'race-vm'}
            def parallel(keys):
                barrier = Barrier(len(keys), timeout=15)
                def submit(key):
                    with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},cookies=cookies) as client:
                        barrier.wait()
                        resp = client.post(PREFIX+'/vms',json=vm,headers={'X-CSRF-Token':csrf,'Idempotency-Key':key})
                        body = resp.json()
                        return resp.status_code,body.get('data'),body.get('error',{}).get('code')
                with ThreadPoolExecutor(max_workers=len(keys)) as pool:
                    return list(pool.map(submit,keys))
            duplicate = parallel([tag+'-duplicate']*4)
            require(all(code==202 for code,_,_ in duplicate),'Concurrent identical requests did not all return 202')
            require(len({data['job_id'] for _,data,_ in duplicate})==1,'Duplicate job IDs created')
            print('PASS: 4 concurrent identical requests produced exactly 1 job',flush=True)
            quota = parallel([tag+'-quota-'+str(i) for i in range(5)])
            accepted = [data for status,data,_ in quota if status==202]
            rejected = [error for status,_,error in quota if status==409]
            require(len(accepted)==2 and rejected==['quota_exceeded']*3,'Expected 2 accepted and 3 quota rejections; got '+str([(s,e) for s,_,e in quota]))
            print('PASS: 5 concurrent requests; 2 accepted, 3 rejected by quota',flush=True)
            jobs = [duplicate[0][1]]+accepted
            allocated = expect(c.get(PREFIX+'/metrics'),200,'Read reserved resources')['allocated']
            require(allocated['vms']==3 and allocated['vcpu']==3 and allocated['disk_gib']==30,'Incorrect reserved capacity')
            print('PASS: Pending allocations counted exactly once',flush=True)
            def drain():
                with ThreadPoolExecutor(max_workers=2) as pool:
                    for _ in range(15):
                        if not any(list(pool.map(lambda _:run_one(factory,app.state.providers),range(2)))):
                            return
                raise RuntimeError('Queue did not drain')
            drain()
            for job in jobs:
                result = expect(c.get(PREFIX+'/jobs/'+job['job_id']),200,'Read creation job')
                require(result['state']=='succeeded','Creation failed: '+str(result.get('error')))
            with worker.connect() as conn:
                counts=conn.execute(text('SELECT count(*),count(DISTINCT job_id) FROM usage_events WHERE owner_id=:uid'),{'uid':uid}).one()
                require(tuple(counts)==(3,3),'Duplicate or missing usage events')
            print('PASS: 2 competing worker threads produced 3 unique usage events',flush=True)
            for i,job in enumerate(jobs):
                expect(c.delete(PREFIX+'/vms/'+job['resource_id'],headers={'X-CSRF-Token':csrf,'Idempotency-Key':tag+'-delete-'+str(i)}),202,'Queue synthetic VM deletion')
            drain()
            require(expect(c.get(PREFIX+'/metrics'),200,'Read released resources')['allocated']['vms']==0,'Quota was not released')
            with worker.connect() as conn:
                counts=conn.execute(text('SELECT count(*),count(DISTINCT job_id) FROM usage_events WHERE owner_id=:uid'),{'uid':uid}).one()
                require(tuple(counts)==(6,6),'Duplicate or missing lifecycle usage events')
            print('PASS: Resources released; 6 distinct lifecycle events retained',flush=True)
            expect(c.post(PREFIX+'/auth/logout',headers={'X-CSRF-Token':csrf}),200,'Logout')
        print('POSTGRESQL CONCURRENCY TEST PASSED (mock compute)',flush=True)
    finally:
        worker.dispose()
        app.state.engine.dispose()


if __name__=='__main__':
    try:
        run()
    except Exception as exc:
        orig=getattr(exc,'orig',None)
        if orig is not None:
            print('FAIL:',type(exc).__name__,'SQLSTATE:',getattr(orig,'sqlstate',None))
        elif type(exc) is RuntimeError:
            print('FAIL:',str(exc))
        else:
            print('FAIL:',type(exc).__name__,'- inspect locally without sharing secrets')
        exit(1)
