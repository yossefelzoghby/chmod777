"""Additional synthetic scenarios on PostgreSQL using app/worker identities."""
from secrets import token_hex,token_urlsafe
from cryptography.fernet import Fernet
from sqlalchemy import create_engine,select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from backend.main import Settings,create_app,CSRF_COOKIE
from backend.jobs.worker import run_one
from backend.database.models import Resource,Reservation
from backend.tests.postgres_smoke import expect,ORIGIN,PREFIX

def run(passwords):
    def url(role): return URL.create('postgresql+psycopg',username=role,password=passwords[role],host='127.0.0.1',port=5432,database='chmod777_dev')
    app=create_app(Settings(url('chmod777_app').render_as_string(hide_password=False),ORIGIN,Fernet.generate_key().decode(),'development'))
    engine=create_engine(url('chmod777_worker'),hide_parameters=True)
    factory=sessionmaker(engine,expire_on_commit=False)
    def require(ok,label):
        if not ok: raise RuntimeError(label)
        print('PASS:',label)
    try:
        tag=token_hex(5);creds={'username':'pg_review_'+tag,'password':'Synthetic-'+token_urlsafe(24)}
        with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN}) as c:
            expect(c.post(PREFIX+'/auth/register',json=creds),201,'register review user');expect(c.post(PREFIX+'/auth/login',json=creds),200,'login review user')
            def write(path,body=None,method='POST',key=None,code=200):
                h={'X-CSRF-Token':c.cookies.get(CSRF_COOKIE)}
                if key: h['Idempotency-Key']=tag+'-'+key
                print('CHECK:',method,path,flush=True)
                return expect(c.request(method,PREFIX+path,json=body,headers=h),code,path)
            def work(j):
                require(run_one(factory,app.state.providers),'worker processed job')
                require(expect(c.get(PREFIX+'/jobs/'+j['id']),200,'job status')['state']=='succeeded','job succeeded')
            require(len(expect(c.get(PREFIX+'/os/templates'),200,'catalog'))==13,'13 catalog records')
            j=write('/vms',{'name':'review','os':'ubuntu-24.04','vcpu':1,'ram_mib':1024,'disk_gib':10,'hostname':'review','access_method':'ssh'},key='vm',code=202);work(j);rid=j['resource_id']
            work(write('/vms/'+rid,{'disk_gib':12},method='PATCH',key='resize',code=202))
            require(expect(c.get(PREFIX+'/vms/'+rid),200,'VM details')['config']['disk_gib']==12,'VM expansion persisted')
            work(write('/vms/'+rid+'/start',key='start',code=202))
            write('/vms/'+rid+'/vnc/session',code=403)
            t=write('/vms/'+rid+'/ssh/session',code=201)
            write('/sessions/'+t['id']+'/mock-consume',{'ticket':t['ticket']});write('/sessions/'+t['id']+'/mock-consume',{'ticket':t['ticket']},code=409)
            work(write('/vms/'+rid+'/shutdown',key='stop',code=202))
            sessions=expect(c.get(PREFIX+'/sessions'),200,'session records');require(sessions[0]['disconnect_reason']=='resource_stopped','worker closed connection record')
            work(write('/vms/'+rid,method='DELETE',key='del',code=202))
            ref='docker.io/library/'+'a'*150+':latest'
            image=write('/images/pull',{'reference':ref},key='pull',code=202);work(image);iid=image['resource_id']
            require(expect(c.get(PREFIX+'/images/'+iid),200,'long reference')['name']==ref,'long reference roundtrip')
            require(expect(c.get(PREFIX+'/metrics'),200,'image allocation')['allocated']['disk_gib']==2,'image storage accounted')
            work(write('/images/'+iid,method='DELETE',key='delimg',code=202))
            require(expect(c.get(PREFIX+'/metrics'),200,'released allocation')['allocated']['disk_gib']==0,'storage released')
            write('/auth/logout')
    finally:
        engine.dispose();app.state.engine.dispose()
    print('POSTGRESQL REVIEW FEATURE CHECKS PASSED')
