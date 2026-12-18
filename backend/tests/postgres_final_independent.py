"""Synthetic PostgreSQL final review scenarios; separate app and worker identities."""
from secrets import token_hex, token_urlsafe
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from backend.main import Settings,create_app,CSRF_COOKIE
from backend.database.models import Resource,User,Job
from backend.services.providers import OperationContext
from backend.services.reset_delivery import MockResetDelivery
from backend.security.container_secrets import resolve_environment
from backend.jobs.worker import run_one
from backend.tests.postgres_smoke import expect,ORIGIN,PREFIX
from backend.tests.postgres_completion import require

def run(passwords):
    def url(role):return URL.create('postgresql+psycopg',username=role,password=passwords[role],host='127.0.0.1',port=5432,database='chmod777_dev')
    tag=token_hex(5);email='pg-'+tag+'@example.com';sink=MockResetDelivery()
    app=create_app(Settings(url('chmod777_app').render_as_string(hide_password=False),ORIGIN,Fernet.generate_key().decode(),'development'),reset_delivery=sink)
    worker=create_engine(url('chmod777_worker'),hide_parameters=True);factory=sessionmaker(worker,expire_on_commit=False)
    try:
        with TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},client=('127.0.0.51',50000)) as c:
            credentials={'username':'pg_final_'+tag,'password':'Synthetic-'+token_urlsafe(24)}
            uid=expect(c.post(PREFIX+'/auth/register',json={**credentials,'email':email}),201,'final registration email')['id']
            expect(c.post(PREFIX+'/auth/login',json=credentials),200,'final login')
            def write(path,body=None,method='POST',key=None,code=200):
                headers={'X-CSRF-Token':c.cookies.get(CSRF_COOKIE)}
                if key: headers['Idempotency-Key']=tag+'-'+key
                return expect(c.request(method,PREFIX+path,json=body,headers=headers),code,path)
            expect(c.post(PREFIX+'/auth/password-reset',json={'email':email}),202,'unverified email request accepted generically')
            require(email not in sink,'unverified email not delivered to')
            write('/account/email/verification',code=202);proof=sink[('verify',email)]
            require(write('/account/email/verification/confirm',{'token':proof})['email_verified'],'verified email persisted')
            write('/account/email/verification/confirm',{'token':proof},code=400)
            wallet=expect(c.get(PREFIX+'/billing/wallet'),200,'wallet')
            require(wallet['balance_milli']==wallet['initial_credit_milli']==1000000,'initial 1000 CT persisted')
            plans=expect(c.get(PREFIX+'/billing/pricing'),200,'versioned pricing')['plans']
            vm_plan=next(p for p in plans if p['resource_type']=='vm')
            req={'resource_type':'vm','duration_seconds':1800,'allocation':{'vcpu':2,'ram_mib':2048,'disk_gib':20},'pricing_version':vm_plan['pricing_version']}
            running=write('/billing/estimate',{**req,'state':'running'})
            stopped=write('/billing/estimate',{**req,'state':'stopped'})
            require(running['estimated_milli']>stopped['estimated_milli']>=0 and not running['billable'],'state-dependent partial-hour estimate, no charge')
            require(expect(c.get(PREFIX+'/billing/wallet'),200,'uncharged wallet')['balance_milli']==1000000,'quote did not mutate wallet')
            def work(j):
                require(run_one(factory,app.state.providers),'worker processed job')
                require(expect(c.get(PREFIX+'/jobs/'+j['id']),200,'job')['state']=='succeeded','mock job succeeded')
            image=write('/images/pull',{'reference':'docker.io/library/alpine:3.21'},key='image',code=202);work(image)
            secret='synthetic-'+token_urlsafe(20)
            cfg={'name':'protected','image_id':image['resource_id'],'cpu_limit':1,'ram_mib':128,'disk_gib':2,'environment':{'DEMO_TOKEN':secret}}
            j=write('/containers',cfg,key='container',code=202)
            require(write('/containers',cfg,key='container',code=202)['id']==j['id'],'encrypted configuration idempotent retry')
            write('/containers',{**cfg,'environment':{'DEMO_TOKEN':'new'}},key='container',code=409)
            with factory() as s:
                import json
                r=s.get(Resource,j['resource_id']);job=s.get(Job,j['id'])
                require(secret not in json.dumps(r.config) and 'DEMO_TOKEN' not in json.dumps(r.config) and 'environment_encrypted' in r.config and job.operation_payload is None,'encrypted environment at rest and no plaintext job payload')
                context=OperationContext(job.id,uid,r.id,'create',False,job.idempotency_key)
                require(resolve_environment(app.state.container_secret_key,context,r)==cfg['environment'],'worker-scoped secret resolution contract')
            work(j)
            payload=expect(c.get(PREFIX+'/containers/'+j['resource_id']),200,'public container')['config']
            require('environment' not in payload and 'environment_encrypted' not in payload,'no plaintext or encrypted secret in public response')
            work(write('/containers/'+j['resource_id'],method='DELETE',key='delete-container',code=202))
            work(write('/images/'+image['resource_id'],method='DELETE',key='delete-image',code=202))
            expect(c.post(PREFIX+'/auth/password-reset',json={'email':email}),202,'verified email reset');reset=sink[email]
            expect(c.post(PREFIX+'/auth/password-reset/confirm',json={'token':reset,'new_password':'Synthetic-'+token_urlsafe(24)}),200,'verified recovery')
            expect(c.get(PREFIX+'/auth/me'),401,'recovered account session revoked')
    finally:
        worker.dispose();app.state.engine.dispose()
    print('POSTGRESQL FINAL INDEPENDENT CHECKS PASSED — synthetic/mock only',flush=True)
