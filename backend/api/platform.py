from fastapi import Depends, Request, Query, Header
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from uuid import UUID
import secrets
from backend.database.models import User, Quota, Resource, Job, JobEvent, Notification, RemoteSession, SecurityEvent, UsageEvent, now
from backend.schemas.resources import VMCreate, ContainerCreate, DockerfileCreate, PullImage, BuildImage, Rename
from backend.services.control import allocation, check_capacity, enqueue, pending, fingerprint, finish, usage, QUOTA_FIELDS
from backend.services.providers import TRANSITIONS
from backend.security.crypto import digest

PREFIX='/api/v1'

def register_platform(app,db,current,permission,out,fail,utc):
    providers=app.state.providers
    def public(r):
        return {'id':r.id,'owner_id':r.owner_id,'name':r.name,'kind':r.kind,'state':r.state,'config':{k:v for k,v in r.config.items() if k!='ssh_public_key'},'created_at':utc(r.created_at),'mock':True}
    def job_view(j): return {'id':j.id,'job_id':j.id,'resource_id':j.resource_id,'operation':j.operation,'state':j.state,'error':j.error,'created_at':utc(j.created_at),'finished_at':utc(j.finished_at)}
    def owned(s,owner,rid,kind=None):
        q=select(Resource).where(Resource.id==str(rid),Resource.owner_id==owner,Resource.state!='deleted')
        if kind: q=q.where(Resource.kind==kind)
        r=s.scalar(q)
        if not r: fail(404,'not_found')
        return r
    def prior(s,owner,key,fp):
        j=s.scalar(select(Job).where(Job.owner_id==owner,Job.idempotency_key==key))
        if j and j.fingerprint!=fp: fail(409,'idempotency_conflict')
        return j
    def create_job(s,owner,kind,name,config,key,operation='create'):
        fp=fingerprint(operation,[kind,name,config]); old=prior(s,owner,key,fp)
        if old: return old
        if not check_capacity(s,owner,allocation(kind,config)): fail(409,'quota_exceeded')
        if not providers.billing.authorize(s,owner,config): fail(409,'insufficient_balance')
        r=Resource(owner_id=owner,kind=kind,name=name,config=config,state='creating');s.add(r);s.flush()
        return enqueue(s,owner,r,operation,key,fp)
    def action_job(s,owner,rid,kind,operation,key):
        fp=fingerprint(operation,[kind,str(rid)]); old=prior(s,owner,key,fp)
        if old: return old
        r=owned(s,owner,rid,kind)
        if pending(s,r.id): fail(409,'operation_in_progress')
        if r.state not in TRANSITIONS[operation][0]: fail(409,'invalid_state')
        if kind=='image' and operation=='delete':
            if any(x.config.get('image_id')==r.id for x in s.scalars(select(Resource).where(Resource.owner_id==owner,Resource.kind=='container',Resource.state!='deleted'))): fail(409,'image_in_use')
        if operation in {'start','restart','resume'} and (not check_capacity(s,owner,{k:0 for k in QUOTA_FIELDS}) or not providers.billing.authorize(s,owner,r.config)): fail(409,'policy_denied')
        return enqueue(s,owner,r,operation,key,fp)
    def key_header(key: str=Header(alias='Idempotency-Key',min_length=8,max_length=100,pattern=r'^[a-zA-Z0-9_.:-]+$')): return key
    @app.get(PREFIX+'/os/templates')
    def templates(request:Request,identity=Depends(current)):
        return out(request,[{'id':x,'name':x,'mock':True} for x in ['ubuntu-24.04','debian-12']])
    @app.get(PREFIX+'/os/templates/{template}')
    def template(template:str,request:Request,identity=Depends(current)):
        if not providers.provisioning.validate_template(template): fail(404,'not_found')
        return out(request,{'id':template,'mock':True})
    @app.post(PREFIX+'/vms',status_code=202)
    @app.post(PREFIX+'/vms/import',status_code=202)
    def create_vm(body:VMCreate,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db)):
        if not providers.provisioning.validate_template(body.os): fail(422,'invalid_template')
        j=create_job(s,identity[0].id,'vm',body.name,body.model_dump(mode='json',exclude={'name'}),key)
        return out(request,job_view(j))
    @app.post(PREFIX+'/containers',status_code=202)
    def create_container(body:ContainerCreate,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db)):
        image=owned(s,identity[0].id,body.image_id,'image')
        if image.state!='stopped' or pending(s,image.id): fail(409,'image_unavailable')
        j=create_job(s,identity[0].id,'container',body.name,body.model_dump(mode='json',exclude={'name'}),key)
        return out(request,job_view(j))
    @app.post(PREFIX+'/dockerfiles',status_code=201)
    def create_dockerfile(body:DockerfileCreate,request:Request,identity=Depends(current),s:Session=Depends(db)):
        r=Resource(owner_id=identity[0].id,kind='dockerfile',name=body.name,state='stopped',config={'content':body.content});s.add(r);s.flush();return out(request,public(r))
    @app.patch(PREFIX+'/dockerfiles/{rid}')
    def edit_dockerfile(rid:UUID,body:DockerfileCreate,request:Request,identity=Depends(current),s:Session=Depends(db)):
        r=owned(s,identity[0].id,rid,'dockerfile');r.name=body.name;r.config={'content':body.content};return out(request,public(r))
    @app.delete(PREFIX+'/dockerfiles/{rid}')
    def delete_dockerfile(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        r=owned(s,identity[0].id,rid,'dockerfile');r.state='deleted';return out(request,{'deleted':True})
    @app.post(PREFIX+'/images/pull',status_code=202)
    def pull(body:PullImage,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db)):
        return out(request,job_view(create_job(s,identity[0].id,'image',body.reference,body.model_dump(),key,'pull')))
    @app.post(PREFIX+'/images/build',status_code=202)
    def build(body:BuildImage,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db)):
        r=owned(s,identity[0].id,body.dockerfile_id,'dockerfile')
        # Immutable snapshot; not executed by the mock, never pass it to a shell.
        return out(request,job_view(create_job(s,identity[0].id,'image',body.name,{'dockerfile_id':r.id,'dockerfile_snapshot':r.config['content']},key,'build')))
    @app.get(PREFIX+'/images/search')
    @app.get(PREFIX+'/registry/search')
    def search_registry(request:Request,q:str=Query('',max_length=100),identity=Depends(current)):
        return out(request,{'mock':True,'results':[x for x in ['docker.io/library/alpine:3.21','docker.io/library/nginx:1.27'] if q.lower() in x]})
    @app.get(PREFIX+'/registry/tags')
    def registry_tags(request:Request,reference:str=Query(...,max_length=100),identity=Depends(current)):
        return out(request,{'mock':True,'tags':{'docker.io/library/alpine':['3.21'],'docker.io/library/nginx':['1.27']}.get(reference,[])})
    def add_resource_routes(kind,path,actions):
        def listing(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(current),s:Session=Depends(db)):
            rows=s.scalars(select(Resource).where(Resource.owner_id==identity[0].id,Resource.kind==kind,Resource.state!='deleted').order_by(Resource.created_at,Resource.id).offset(offset).limit(limit))
            return out(request,[public(r) for r in rows])
        def detail(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
            return out(request,public(owned(s,identity[0].id,rid,kind)))
        app.add_api_route(PREFIX+path,listing,methods=['GET'],name=kind+'_list')
        app.add_api_route(PREFIX+path+'/{rid}',detail,methods=['GET'],name=kind+'_detail')
        if kind!='dockerfile':
            def delete(rid:UUID,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db)):
                return out(request,job_view(action_job(s,identity[0].id,rid,kind,'delete',key)))
            app.add_api_route(PREFIX+path+'/{rid}',delete,methods=['DELETE'],status_code=202,name=kind+'_delete')
        for op in actions:
            def make(operation):
                def act(rid:UUID,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db)):
                    return out(request,job_view(action_job(s,identity[0].id,rid,kind,operation,key)))
                return act
            app.add_api_route(PREFIX+path+'/{rid}/'+op,make(op),methods=['POST'],status_code=202,name=kind+'_'+op)
        if kind in {'vm','container'}:
            def metrics(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
                r=owned(s,identity[0].id,rid,kind);return out(request,{'id':r.id,'state':r.state,'mock':True,'samples':[]})
            app.add_api_route(PREFIX+path+'/{rid}/metrics',metrics,methods=['GET'],name=kind+'_metrics')
    add_resource_routes('vm','/vms',['start','shutdown','force-stop','restart','pause','resume'])
    add_resource_routes('container','/containers',['start','stop','restart','pause','resume'])
    add_resource_routes('image','/images',[])
    add_resource_routes('dockerfile','/dockerfiles',[])
    @app.patch(PREFIX+'/vms/{rid}')
    def rename_vm(rid:UUID,body:Rename,request:Request,identity=Depends(current),s:Session=Depends(db)):
        r=owned(s,identity[0].id,rid,'vm');r.name=body.name;return out(request,public(r))
    @app.get(PREFIX+'/vms/{rid}/network')
    def vm_network(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        return out(request,providers.network.describe(s,owned(s,identity[0].id,rid,'vm')))
    @app.get(PREFIX+'/vms/{rid}/usage')
    def vm_usage(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        r=owned(s,identity[0].id,rid,'vm');return out(request,[{'event_id':e.id,'event_type':e.event_type,'occurred_at':utc(e.occurred_at)} for e in s.scalars(select(UsageEvent).where(UsageEvent.resource_id==r.id,UsageEvent.owner_id==identity[0].id).order_by(UsageEvent.occurred_at.desc()).limit(100))])
    @app.get(PREFIX+'/containers/{rid}/logs')
    def logs(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        owned(s,identity[0].id,rid,'container');return out(request,{'mock':True,'lines':[]})
    def remote_ticket(s,identity,rid,kind,method):
        u,auth=identity;r=owned(s,u.id,rid,kind)
        if not providers.remote.authorize(r,method): fail(409,'remote_unavailable')
        if not check_capacity(s,u.id,{'remote_sessions':1}): fail(409,'quota_exceeded')
        token=secrets.token_urlsafe(32); row=RemoteSession(owner_id=u.id,resource_id=r.id,auth_session_id=auth.id,method=method,ticket_hash=digest(token),expires_at=now()+60);s.add(row);s.flush()
        return {'id':row.id,'ticket':token,'expires_at':utc(row.expires_at),'mock':True,'gateway_available':False}
    def add_remote(path,kind,method):
        def create(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
            return out(request,remote_ticket(s,identity,rid,kind,method))
        app.add_api_route(PREFIX+path,create,methods=['POST'],status_code=201,name=method+'_session')
    add_remote('/vms/{rid}/ssh/session','vm','ssh');add_remote('/vms/{rid}/vnc/session','vm','vnc');add_remote('/containers/{rid}/terminal/session','container','terminal')
    @app.get(PREFIX+'/sessions')
    def sessions(request:Request,identity=Depends(current),s:Session=Depends(db)):
        return out(request,[{'id':r.id,'resource_id':r.resource_id,'method':r.method,'expires_at':utc(r.expires_at),'revoked_at':utc(r.revoked_at)} for r in s.scalars(select(RemoteSession).where(RemoteSession.owner_id==identity[0].id).order_by(RemoteSession.expires_at.desc()).limit(100))])
    @app.delete(PREFIX+'/sessions/{sid}')
    def revoke_session(sid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        r=s.scalar(select(RemoteSession).where(RemoteSession.id==str(sid),RemoteSession.owner_id==identity[0].id))
        if not r: fail(404,'not_found')
        r.revoked_at=now();return out(request,{'revoked':True})
    @app.get(PREFIX+'/jobs')
    def jobs(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(current),s:Session=Depends(db)):
        return out(request,[job_view(j) for j in s.scalars(select(Job).where(Job.owner_id==identity[0].id).order_by(Job.created_at.desc(),Job.id).offset(offset).limit(limit))])
    def owned_job(s,owner,jid):
        j=s.scalar(select(Job).where(Job.id==str(jid),Job.owner_id==owner))
        if not j: fail(404,'not_found')
        return j
    @app.get(PREFIX+'/jobs/{jid}')
    def job(jid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        j=owned_job(s,identity[0].id,jid)
        return out(request,{**job_view(j),'events':[{'state':e.state,'timestamp':utc(e.timestamp)} for e in s.scalars(select(JobEvent).where(JobEvent.job_id==j.id).order_by(JobEvent.timestamp))]})
    @app.post(PREFIX+'/jobs/{jid}/cancel')
    def cancel(jid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        j=owned_job(s,identity[0].id,jid)
        if j.state!='pending' or j.system_action: fail(409,'not_cancellable')
        r=s.get(Resource,j.resource_id)
        if r and r.state=='creating': r.state='failed'
        finish(s,j,'cancelled');return out(request,job_view(j))
    @app.get(PREFIX+'/notifications')
    def notifications(request:Request,identity=Depends(current),s:Session=Depends(db)):
        return out(request,[{'id':n.id,'code':n.code,'job_id':n.job_id,'acknowledged':n.acknowledged,'created_at':utc(n.created_at)} for n in s.scalars(select(Notification).where(Notification.owner_id==identity[0].id).order_by(Notification.created_at.desc()).limit(100))])
    @app.post(PREFIX+'/notifications/{nid}/acknowledge')
    def acknowledge(nid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db)):
        n=s.scalar(select(Notification).where(Notification.id==str(nid),Notification.owner_id==identity[0].id))
        if not n: fail(404,'not_found')
        n.acknowledged=True;return out(request,{'acknowledged':True})
    @app.get(PREFIX+'/metrics')
    def metrics(request:Request,identity=Depends(current),s:Session=Depends(db)):
        q=s.get(Quota,identity[0].id);return out(request,{'allocated':usage(s,identity[0].id),'quota':{k:getattr(q,k) for k in QUOTA_FIELDS},'mock':True})
    @app.get(PREFIX+'/activity')
    def activity(request:Request,identity=Depends(current),s:Session=Depends(db)):
        return out(request,[{'id':j.id,'state':j.state,'operation':j.operation,'created_at':utc(j.created_at)} for j in s.scalars(select(Job).where(Job.owner_id==identity[0].id).order_by(Job.created_at.desc()).limit(100))])
    def add_billing(view):
        def billing(request:Request,identity=Depends(current),s:Session=Depends(db)):
            return out(request,providers.billing.view(s,identity[0].id,view))
        app.add_api_route(PREFIX+'/billing/'+view,billing,methods=['GET'],name='billing_'+view)
    for view in ['wallet','pricing','usage','transactions','summary']: add_billing(view)
    @app.get(PREFIX+'/admin/resources')
    def resources(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(permission('resource.manage_all')),s:Session=Depends(db)):
        # Never return user Dockerfile content or guest configuration across tenants.
        return out(request,[{'id':r.id,'owner_id':r.owner_id,'kind':r.kind,'name':r.name,'state':r.state} for r in s.scalars(select(Resource).order_by(Resource.id).offset(offset).limit(limit))])
    @app.get(PREFIX+'/admin/security')
    def security(request:Request,identity=Depends(permission('security.read')),s:Session=Depends(db)):
        return out(request,[{'request_id':e.request_id,'code':e.code,'timestamp':utc(e.timestamp)} for e in s.scalars(select(SecurityEvent).order_by(SecurityEvent.timestamp.desc()).limit(100))])
