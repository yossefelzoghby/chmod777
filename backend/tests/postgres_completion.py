"""Synthetic PG-only checks; requires migrated local development DB and four identities."""
import base64, time
from secrets import token_hex,token_urlsafe,token_bytes
from unittest.mock import patch
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,select,update,func
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from backend.main import Settings,create_app,CSRF_COOKIE
from backend.security.crypto import PH,totp
from backend.database.models import User,Quota,AuthSession,MockWallet,MockDebit,Reservation,UsageEvent
from backend.jobs.worker import run_one
from backend.tests.postgres_smoke import expect,ORIGIN,PREFIX

def require(ok,label):
    if not ok: raise RuntimeError(label)
    print('PASS:',label,flush=True)

def run(passwords):
    def url(role): return URL.create('postgresql+psycopg',username=role,password=passwords[role],host='127.0.0.1',port=5432,database='chmod777_dev')
    key=Fernet.generate_key();secret=base64.b32encode(token_bytes(20)).decode();tag=token_hex(5)
    app=create_app(Settings(url('chmod777_app').render_as_string(hide_password=False),ORIGIN,key.decode(),'development'))
    worker=create_engine(url('chmod777_worker'),hide_parameters=True);owner=create_engine(url('chmod777_migration'),hide_parameters=True)
    factory=sessionmaker(worker,expire_on_commit=False);trusted=sessionmaker(owner,expire_on_commit=False)
    admin_id=None
    try:
        admin_pw='Synthetic-'+token_urlsafe(24)
        with trusted.begin() as s:
            admin=User(username='pg_admin_'+tag,password_hash=PH.hash(admin_pw),role='admin',mfa_encrypted=Fernet(key).encrypt(secret.encode()).decode());s.add(admin);s.flush();admin_id=admin.id;s.add(Quota(user_id=admin_id))
        with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},client=('127.0.0.42',50000)) as c, TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},client=('127.0.0.43',50001)) as a:
            creds={'username':'pg_complete_'+tag,'password':'Synthetic-'+token_urlsafe(24)}
            uid=expect(c.post(PREFIX+'/auth/register',json=creds),201,'completion register')['id'];expect(c.post(PREFIX+'/auth/login',json=creds),200,'completion login')
            def write(client,path,body=None,method='POST',key=None,code=200):
                h={'X-CSRF-Token':client.cookies.get(CSRF_COOKIE)}
                if key: h['Idempotency-Key']=tag+'-'+key
                return expect(client.request(method,PREFIX+path,json=body,headers=h),code,path)
            def work(j):
                require(run_one(factory,app.state.providers),'worker handled typed job')
                require(expect(c.get(PREFIX+'/jobs/'+j['id']),200,'job status')['state']=='succeeded','job completed')
            vm={'name':'complete','os':'ubuntu-24.04','vcpu':1,'ram_mib':1024,'disk_gib':10,'hostname':'complete'}
            j=write(c,'/vms',vm,key='cancel',code=202);write(c,'/jobs/'+j['id']+'/cancel')
            require(expect(c.get(PREFIX+'/metrics'),200,'cancel allocation')['allocated']['disk_gib']==0,'cancelled reservation released')
            j=write(c,'/vms',vm,key='vm',code=202);work(j);rid=j['resource_id']
            j=write(c,'/vms/'+rid+'/configure',{'disk_gib':15,'ram_mib':2048},key='resize',code=202)
            require(expect(c.get(PREFIX+'/metrics'),200,'queued reservation')['allocated']['disk_gib']==15,'queued resize reserved capacity')
            work(j)
            with trusted() as s:
                e=s.scalar(select(UsageEvent).where(UsageEvent.job_id==j['id']));require(e is not None and e.event_type=='configure' and e.allocation['disk_gib']==15,'confirmed resize event persisted')
            work(write(c,'/vms/'+rid,method='DELETE',key='vm-delete',code=202))
            image=write(c,'/images/pull',{'reference':'docker.io/library/alpine:3.21'},key='img',code=202);work(image);iid=image['resource_id']
            net=write(c,'/networks',{'name':'isolated'},code=201)['id']
            cfg={'name':'complete','image_id':iid,'cpu_limit':1,'ram_mib':128,'disk_gib':2,'command':['echo','test'],'environment':{'MODE':'test'},'ports':[{'container_port':8080}],'volumes':[{'name':'data','target':'/data','size_gib':3}],'restart_policy':'on-failure','network_id':net}
            write(c,'/containers',{**cfg,'privileged':True},key='bad-container',code=422)
            ct=write(c,'/containers',cfg,key='container',code=202);work(ct)
            require(expect(c.get(PREFIX+'/metrics'),200,'container quota')['allocated']['disk_gib']==7,'image, container and volume storage accounted')
            work(write(c,'/containers/'+ct['resource_id'],method='DELETE',key='ct-delete',code=202));work(write(c,'/images/'+iid,method='DELETE',key='img-delete',code=202))
            # Trusted synthetic posted debit fixture, not a charge calculation or browser endpoint.
            with trusted.begin() as s: s.add(MockDebit(owner_id=uid,amount_milli=1250));s.get(MockWallet,uid).balance_milli=998750
            require(expect(c.get(PREFIX+'/billing/summary'),200,'billing summary')['spending_milli']==1250,'nonzero posted synthetic spending')
            expect(c.get(PREFIX+'/admin/billing'),403,'normal user admin billing denied')
            t=int(time.time());expect(a.post(PREFIX+'/auth/login',json={'username':'pg_admin_'+tag,'password':admin_pw,'otp':totp(secret,t//30)}),200,'synthetic MFA admin login')
            with patch('backend.main.now',lambda:t+30):
                body={'password':admin_pw,'otp':totp(secret,(t+30)//30),'reason':'synthetic verification','amount_milli':500}
                require(write(a,'/admin/users/'+uid+'/credits',body,key='credit')['balance_milli']==999250,'admin credit applied')
            summary=expect(a.get(PREFIX+'/admin/users/'+uid+'/billing'),200,'admin wallet and history');require(summary['summary']['spending_milli']==1250,'admin spending view')
            require(any(r['owner_id']==uid and r['amount_milli']==-1250 for r in expect(a.get(PREFIX+'/admin/billing?limit=100'),200,'admin global transactions')['transactions']['records']),'global debit view')
            write(a,'/auth/logout');write(c,'/auth/logout')
    finally:
        # Preserve audit history, disable only the exact synthetic admin created by this test.
        if admin_id:
            with trusted.begin() as s:
                s.execute(update(User).where(User.id==admin_id).values(status='inactive'))
                s.execute(update(AuthSession).where(AuthSession.user_id==admin_id,AuthSession.ended_at.is_(None)).values(ended_at=int(time.time())))
        owner.dispose();worker.dispose();app.state.engine.dispose()
    print('POSTGRESQL COMPLETION CHECKS PASSED — synthetic fixtures and mock runtime',flush=True)
