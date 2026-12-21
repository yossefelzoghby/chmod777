"""Actual restricted-role PostgreSQL checks for the six independent closeout gates."""
import base64,os,time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from secrets import token_hex,token_urlsafe,token_bytes
from unittest.mock import patch
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from backend.main import app_factory,CSRF_COOKIE
from backend.database.models import User,Quota,AuthSession,MockWallet,MockDebit,UsageEvent,Job,AuditLog,Resource,PasswordReset,now
from backend.security.crypto import PH,totp,digest
from backend.jobs.worker import run_one
from backend.services.health import beat
from backend.services.retention import RETENTION_SECONDS
from backend.tests.postgres_smoke import ORIGIN,PREFIX,expect
from backend.tests.postgres_completion import require
from backend.tests.test_independent_closeout import mailbox,mail_token,seed_history,history_check,expiration_check,contract

def run(passwords):
    def url(role):return URL.create('postgresql+psycopg',username=role,password=passwords[role],host='127.0.0.1',port=5432,database='chmod777_dev')
    tag=token_hex(5);key=Fernet.generate_key();secret=base64.b32encode(token_bytes(20)).decode()
    admin_pw='Synthetic-'+token_urlsafe(24);admin_id=None
    worker=create_engine(url('chmod777_worker'),hide_parameters=True)
    engine=create_engine(url('chmod777_migration'),hide_parameters=True)
    trusted=sessionmaker(engine,expire_on_commit=False);work_factory=sessionmaker(worker,expire_on_commit=False)
    app=None
    try:
        with mailbox() as (inbox,port):
            # Exercise the normal development entry point and its configured local SMTP adapter.
            with patch.dict(os.environ,{'DATABASE_URL':url('chmod777_app').render_as_string(hide_password=False),'APP_ORIGIN':ORIGIN,'APP_MODE':'development','MFA_ENCRYPTION_KEY':key.decode(),'DEV_EMAIL_MODE':'local_smtp','DEV_SMTP_PORT':str(port),'DEV_SMTP_HOST':'127.0.0.1'}):
                app=app_factory()
            with trusted.begin() as s:
                admin=User(username='pg_close_admin_'+tag,password_hash=PH.hash(admin_pw),role='admin',mfa_encrypted=Fernet(key).encrypt(secret.encode()).decode())
                s.add(admin);s.flush();admin_id=admin.id;s.add(Quota(user_id=admin_id))
            with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},client=('127.0.0.61',50000)) as c,TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},client=('127.0.0.62',50000)) as other,TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},client=('127.0.0.63',50000)) as a:
                creds={'username':'pg_close_'+tag,'password':'Synthetic-'+token_urlsafe(24)}
                email='pg-close-'+tag+'@example.com'
                uid=expect(c.post(PREFIX+'/auth/register',json={**creds,'email':email}),201,'closeout registration')['id']
                expect(c.post(PREFIX+'/auth/login',json=creds),200,'closeout login')
                def write(client,path,body=None,method='POST',code=200,key=None):
                    h={'X-CSRF-Token':client.cookies.get(CSRF_COOKIE)}
                    if key:h['Idempotency-Key']=tag+'-'+key
                    return expect(client.request(method,PREFIX+path,json=body,headers=h),code,path)
                def work(client,j,state='succeeded'):
                    require(run_one(work_factory,app.state.providers),'restricted worker handled job')
                    require(expect(client.get(PREFIX+'/jobs/'+j['id']),200,'read job')['state']==state,'worker state '+state)
                vm={'name':'closeout','os':'ubuntu-24.04','hostname':'closeout','vcpu':1,'ram_mib':1024,'disk_gib':10}
                j=write(c,'/vms',vm,code=202,key='vm');work(c,j);rid=j['resource_id'];p='/vms/'+rid
                csrf=c.cookies.get(CSRF_COOKIE);cookies=dict(c.cookies);barrier=Barrier(3,timeout=15)
                def submit(route):
                    path,method=route
                    with TestClient(app,base_url=ORIGIN,cookies=cookies,headers={'Origin':ORIGIN}) as client:
                        barrier.wait()
                        r=client.request(method,PREFIX+path,json={'disk_gib':15},headers={'X-CSRF-Token':csrf,'Idempotency-Key':tag+'-same-resize'})
                        return r.status_code,r.json().get('data',{})
                with ThreadPoolExecutor(max_workers=3) as pool:
                    results=list(pool.map(submit,[(p,'PATCH'),(p+'/configure','POST'),(p+'/disk/expand','POST')]))
                require(all(code==202 for code,_ in results) and len({x['id'] for _,x in results})==1,'concurrent PATCH/configure/disk duplicate produces one job')
                j=results[0][1]
                require(expect(c.get(PREFIX+p),200,'unmodified VM')['config']['disk_gib']==10,'no synchronous runtime mutation')
                require(expect(c.get(PREFIX+'/metrics'),200,'pending quota')['allocated']['disk_gib']==15,'one allocation reservation')
                write(c,'/jobs/'+j['id']+'/cancel')
                require(expect(c.get(PREFIX+'/metrics'),200,'cancelled quota')['allocated']['disk_gib']==10,'cancel releases reservation')
                j=write(c,p+'/disk/expand',{'disk_gib':16},code=202,key='fail-resize')
                with patch.object(app.state.providers.virtualization,'configure',side_effect=ValueError('synthetic provider failure')):
                    work(c,j,'failed')
                require(expect(c.get(PREFIX+'/metrics'),200,'failed quota')['allocated']['disk_gib']==10,'provider failure restores reservation')
                j=write(c,p+'/configure',{'disk_gib':16},code=202,key='policy-resize')
                with trusted.begin() as s:s.get(Job,j['id']).operation_payload={'disk_gib':16,'name':'tampered'}
                work(c,j,'failed')
                require(expect(c.get(PREFIX+'/metrics'),200,'tampered allocation')['allocated']['disk_gib']==10,'worker rejects altered typed payload and restores quota')
                j=write(c,p,{'disk_gib':17,'name':'changed'},method='PATCH',code=202,key='success-resize');work(c,j)
                require(expect(c.get(PREFIX+p),200,'persisted VM')['name']=='changed','combined name and hardware update committed by worker')
                ocreds={'username':'pg_close_other_'+tag,'password':'Synthetic-'+token_urlsafe(24)}
                oid=expect(other.post(PREFIX+'/auth/register',json=ocreds),201,'other account')['id'];expect(other.post(PREFIX+'/auth/login',json=ocreds),200,'other login')
                j=write(other,'/vms',vm,code=202,key='other-vm');work(other,j);orid=j['resource_id']
                with trusted() as s:
                    aid=s.scalar(select(AuthSession.id).where(AuthSession.user_id==uid))
                    oaid=s.scalar(select(AuthSession.id).where(AuthSession.user_id==oid))
                seed_history(trusted,uid,rid,aid,oid,orid,oaid,123)
                history_check(app,c,uid,oid,orid,rid)
                require(True,'six history pagination contracts: >100 records, stable order, tenant isolation')
                t=now()
                expiration_check(app.state.sessions,uid,rid,t)
                require(True,'independent maintenance finalizes sessions, prunes expired tokens and rate buckets, idempotent')
                # SMTP: actual local transport, not an injected dict.
                r=c.post(PREFIX+'/account/email/verification',headers={'X-CSRF-Token':c.cookies.get(CSRF_COOKIE)})
                expect(r,202,'SMTP verification');proof=mail_token(inbox);require(proof not in r.text,'no proof in public response')
                write(c,'/account/email/verification/confirm',{'token':proof});write(c,'/account/email/verification/confirm',{'token':proof},code=400)
                r=c.post(PREFIX+'/auth/password-reset',json={'email':email});expect(r,202,'SMTP self reset');reset=mail_token(inbox)
                require(reset not in r.text,'no reset token in API response')
                with trusted.begin() as s:s.scalar(select(PasswordReset).where(PasswordReset.token_hash==digest(reset))).expires_at=now()-1
                expect(c.post(PREFIX+'/auth/password-reset/confirm',json={'token':reset,'new_password':creds['password']}),400,'expired reset rejected')
                inbox.fail=True;expect(c.post(PREFIX+'/auth/password-reset',json={'email':email}),202,'delivery failure remains generic')
                with trusted() as s:require(not list(s.scalars(select(PasswordReset).where(PasswordReset.user_id==uid,PasswordReset.used_at.is_(None)))),'failed delivery invalidated token')
                inbox.fail=False
                expect(a.post(PREFIX+'/auth/login',json={'username':'pg_close_admin_'+tag,'password':admin_pw,'otp':totp(secret,now()//30)}),200,'synthetic admin login')
                first=a.get(PREFIX+'/admin/security?limit=100');second=a.get(PREFIX+'/admin/security?limit=100&offset=100')
                require(len(expect(first,200,'admin security page 1'))==100 and len(expect(second,200,'admin security page 2'))>0,'admin security pagination')
                contract(app,second,'GET','/admin/security')
                expect(c.get(PREFIX+'/admin/health'),403,'health forbidden to tenant')
                beat(work_factory,tag,now()-120)
                # Earlier active worker heartbeats can exist in a rerun; freshest heartbeat must be healthy after new beat.
                beat(work_factory,tag)
                require(expect(a.get(PREFIX+'/admin/health'),200,'restricted health')['worker']=='healthy','restricted worker heartbeat verified')
                from backend.admin.health import main as health_main
                with patch.dict(os.environ,{'DATABASE_URL':url('chmod777_app').render_as_string(hide_password=False),'APP_MODE':'development'}):
                    require(health_main()==0,'restricted local health probe')

                # Preserve ledger and resource references during synthetic account anonymization.
                epoch=now()+30
                def admin_action(path,code=200):
                    nonlocal epoch
                    epoch+=30
                    with patch('backend.main.now',lambda:epoch):
                        return write(a,path,{'password':admin_pw,'otp':totp(secret,epoch//30),'reason':'synthetic review','confirm':True},code=code)
                admin_action('/admin/users/'+uid+'/reset-password',202);reset=mail_token(inbox)
                r=c.post(PREFIX+'/auth/password-reset/confirm',json={'token':reset,'new_password':creds['password']});expect(r,200,'SMTP admin reset consumed')
                expect(c.post(PREFIX+'/auth/password-reset/confirm',json={'token':reset,'new_password':creds['password']}),400,'reused token rejected')
                expect(c.post(PREFIX+'/auth/login',json=creds),200,'login after reset')
                work(c,write(c,p,method='DELETE',code=202,key='delete'));work(other,write(other,'/vms/'+orid,method='DELETE',code=202,key='other-delete'))
                admin_action('/admin/users/'+uid+'/deactivate');admin_action('/admin/users/'+uid+'/soft-delete')
                admin_action('/admin/users/'+uid+'/anonymize',409)
                with trusted.begin() as s:s.get(User,uid).deleted_at=epoch-RETENTION_SECONDS-1
                require(not admin_action('/admin/users/'+uid+'/anonymize')['replayed'],'anonymization applied')
                require(admin_action('/admin/users/'+uid+'/anonymize')['replayed'],'anonymization idempotent')
                with trusted() as s:
                    u=s.get(User,uid)
                    require(u.email is None and u.username.startswith('~deleted-') and u.password_hash=='!anonymized','profile and credentials anonymized')
                    require(s.get(MockWallet,uid) is not None and s.get(Resource,rid).owner_id==uid and s.scalar(select(MockDebit).where(MockDebit.owner_id==uid).limit(1)) is not None and s.scalar(select(UsageEvent).where(UsageEvent.owner_id==uid).limit(1)) is not None,'audit/billing/resource references retained')
                    require(s.scalar(select(AuditLog).where(AuditLog.target_id==uid,AuditLog.action=='account_anonymize',AuditLog.result=='succeeded').limit(1)) is not None,'anonymization audited')
                write(other,'/auth/logout')
    finally:
        if admin_id:
            from sqlalchemy import update
            with trusted.begin() as s:
                s.execute(update(User).where(User.id==admin_id).values(status='inactive'))
                s.execute(update(AuthSession).where(AuthSession.user_id==admin_id,AuthSession.ended_at.is_(None)).values(ended_at=now()))
        if app:app.state.engine.dispose()
        engine.dispose();worker.dispose()
    print('POSTGRESQL 0006 INDEPENDENT CLOSEOUT CHECKS PASSED — local SMTP, mock providers',flush=True)
