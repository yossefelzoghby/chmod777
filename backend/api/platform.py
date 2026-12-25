from fastapi import Depends, Request, Response, Query, Header
from sqlalchemy import select, update, or_, func
from sqlalchemy.orm import Session
from uuid import UUID, uuid4
import secrets
from backend.database.models import User, Quota, Resource, Job, JobEvent, Notification, RemoteSession, SecurityEvent, UsageEvent, OSTemplate, ImageAccess, TenantNetwork, VMDisk, ContainerVolume, TenantRuntimeIdentity, Reservation, AuditLog, now
from backend.schemas.resources import VMCreate, ContainerCreate, DockerfileCreate, PullImage, BuildImage, Rename, VMUpdate, TicketConsume, TemplateToggle, CreditChange, PricingChange, Estimate, NetworkCreate, Sensitive, DiskExpand, PricingPlanChange
from backend.services.control import allocation, check_capacity, enqueue, pending, fingerprint, finish, usage, QUOTA_FIELDS, capacity_lock, release_failed, cancel_reservation, configure_snapshot, emit_usage, image_in_use
from backend.services.providers import TRANSITIONS, OperationContext
from backend.security.container_secrets import protect_config, container_fingerprint
from backend.schemas.final_responses import EstimateResponse, WalletResponse, PlansResponse
from backend.security.crypto import digest
from backend.services.catalog import CATALOG, catalog, validate
from backend.services.remote import close, view as remote_view, live_filter
from backend.services.pagination import page_params, page, response as paged

PREFIX='/api/v1'

def register_platform(app,db,current,permission,out,fail,utc,reauthorize):
    providers=app.state.providers
    def public(r):
        return {'id':r.id,'owner_id':r.owner_id,'name':r.name,'kind':r.kind,'state':r.state,'config':{k:v for k,v in r.config.items() if k not in {'ssh_public_key','environment','environment_encrypted','dockerfile_snapshot'}},'created_at':utc(r.created_at),'mock':True}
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
        fp=container_fingerprint(app.state.container_secret_key,owner,operation,name,config) if kind=='container' else fingerprint(operation,[kind,name,config]); old=prior(s,owner,key,fp)
        if old: return old
        if not check_capacity(s,owner,allocation(kind,config),providers.host): fail(409,'quota_exceeded')
        if not providers.billing.authorize(s,owner,{"resource_type":kind,"allocation":allocation(kind,config),"operation":operation}): fail(409,'insufficient_balance')
        if kind=='container':
            requested={(p['requested_host_port'],p['protocol']) for p in config.get('ports',[]) if p['requested_host_port'] is not None}
            if requested:
                for other in s.scalars(select(Resource).where(Resource.kind=='container',Resource.state!='deleted')):
                    reservation=s.get(Reservation,other.id)
                    if reservation and reservation.released_at is not None: continue
                    if requested & {(p['requested_host_port'],p['protocol']) for p in other.config.get('ports',[]) if p['requested_host_port'] is not None}: fail(409,'host_port_unavailable')
        rid=str(uuid4())
        stored=protect_config(app.state.container_secret_key,owner,rid,config) if kind=='container' else config
        r=Resource(id=rid,owner_id=owner,kind=kind,name=name,config=stored,state='creating');s.add(r);s.flush()
        s.add(Reservation(resource_id=r.id,allocation=allocation(kind,config)))
        if kind=='vm': s.add(VMDisk(resource_id=r.id,size_gib=config['disk_gib']))
        if kind=='container':
            if not s.get(TenantRuntimeIdentity,owner): s.add(TenantRuntimeIdentity(owner_id=owner,runtime_ref='mock-tenant-'+owner))
            for v in config.get('volumes',[]): s.add(ContainerVolume(resource_id=r.id,**v))
        return enqueue(s,owner,r,operation,key,fp)
    def action_job(s,owner,rid,kind,operation,key):
        fp=fingerprint(operation,[kind,str(rid)]); old=prior(s,owner,key,fp)
        if old: return old
        capacity_lock(s)
        r=owned(s,owner,rid,kind)
        if pending(s,r.id): fail(409,'operation_in_progress')
        if r.state not in TRANSITIONS[operation][0]: fail(409,'invalid_state')
        if kind=='image' and operation=='delete':
            if image_in_use(s,r.id): fail(409,'image_in_use')
        if operation in {'start','restart','resume'}:
            if not check_capacity(s,owner,{k:0 for k in QUOTA_FIELDS},providers.host): fail(409,'quota_exceeded')
            if not providers.billing.authorize(s,owner,{"resource_type":kind,"allocation":allocation(kind,r.config),"operation":operation}): fail(409,'insufficient_balance')
        return enqueue(s,owner,r,operation,key,fp)
    def key_header(key: str=Header(alias='Idempotency-Key',min_length=8,max_length=100,pattern=r'^[a-zA-Z0-9_.:-]+$')): return key
    @app.get(PREFIX+'/os/templates')
    def templates(request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,catalog(s))
    @app.get(PREFIX+'/os/templates/{template}')
    def template(template:str,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        row=next((x for x in catalog(s) if x['id']==template),None)
        if not row: fail(404,'not_found')
        return out(request,row)
    @app.patch(PREFIX+'/admin/os/templates/{template}')
    def toggle_template(template:str,body:TemplateToggle,request:Request,identity=Depends(permission('resource.manage_all')),s:Session=Depends(db, scope="function")):
        reauthorize(request,identity[0],body,'template_toggle',identity[0].id)
        if template not in CATALOG: fail(404,'not_found')
        capacity_lock(s)
        s.merge(OSTemplate(id=template,enabled=body.enabled,metadata_json=CATALOG[template]))
        s.add(AuditLog(actor_id=identity[0].id,target_id=identity[0].id,action='template_toggle:'+template[:40],reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,{**CATALOG[template],'available':body.enabled})
    @app.post(PREFIX+'/vms',status_code=202)
    @app.post(PREFIX+'/vms/import',status_code=202)
    def create_vm(body:VMCreate,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
        capacity_lock(s)
        if not providers.provisioning.validate_template(body.os) or not validate(s,body.model_dump()): fail(422,'invalid_template_configuration')
        j=create_job(s,identity[0].id,'vm',body.name,body.model_dump(mode='json',exclude={'name'}),key)
        return out(request,job_view(j))
    @app.post(PREFIX+'/containers',status_code=202)
    def create_container(body:ContainerCreate,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
        capacity_lock(s)
        image=authorized_image(s,identity[0].id,body.image_id)
        if body.network_id:
            net=s.get(TenantNetwork,str(body.network_id))
            if not net or net.owner_id!=identity[0].id or not net.enabled: fail(404,'not_found')
        if image.state!='stopped' or pending(s,image.id): fail(409,'image_unavailable')
        j=create_job(s,identity[0].id,'container',body.name,body.model_dump(mode='json',exclude={'name'}),key)
        return out(request,job_view(j))
    @app.post(PREFIX+'/dockerfiles',status_code=201)
    def create_dockerfile(body:DockerfileCreate,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        r=Resource(owner_id=identity[0].id,kind='dockerfile',name=body.name,state='stopped',config={'content':body.content,'format':body.format});s.add(r);s.flush();return out(request,public(r))
    @app.patch(PREFIX+'/dockerfiles/{rid}')
    def edit_dockerfile(rid:UUID,body:DockerfileCreate,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        r=owned(s,identity[0].id,rid,'dockerfile');r.name=body.name;r.config={'content':body.content,'format':body.format};return out(request,public(r))
    @app.delete(PREFIX+'/dockerfiles/{rid}')
    def delete_dockerfile(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        r=owned(s,identity[0].id,rid,'dockerfile');r.state='deleted';return out(request,{'deleted':True})
    @app.post(PREFIX+'/images/pull',status_code=202)
    def pull(body:PullImage,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,job_view(create_job(s,identity[0].id,'image',body.reference,{**body.model_dump(),'disk_gib':providers.podman.image_size_gib(body.model_dump())},key,'pull')))
    @app.post(PREFIX+'/images/build',status_code=202)
    def build(body:BuildImage,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
        r=owned(s,identity[0].id,body.dockerfile_id,'dockerfile')
        # Immutable snapshot; not executed by the mock, never pass it to a shell.
        return out(request,job_view(create_job(s,identity[0].id,'image',body.name,{'dockerfile_id':r.id,'dockerfile_snapshot':r.config['content'],'format':r.config.get('format','Dockerfile'),'disk_gib':providers.podman.image_size_gib(r.config)},key,'build')))
    def image_query(owner):
        return select(Resource).where(Resource.kind=='image',Resource.state!='deleted',or_(Resource.owner_id==owner,Resource.id.in_(select(ImageAccess.image_id).where(ImageAccess.user_id==owner))))
    def authorized_image(s,owner,rid):
        row=s.scalar(image_query(owner).where(Resource.id==str(rid)))
        if not row: fail(404,'not_found')
        return row
    @app.get(PREFIX+'/images/search')
    def search_local(request:Request,q:str=Query('',max_length=100),identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,{'mock':True,'results':[public(r) for r in s.scalars(image_query(identity[0].id).where(Resource.name.contains(q,autoescape=True)).order_by(Resource.id).limit(100))]})
    @app.post(PREFIX+'/images/{rid}/share/{user_id}')
    def share_image(rid:UUID,user_id:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        capacity_lock(s)
        r=owned(s,identity[0].id,rid,'image')
        target=s.scalar(select(User.status).where(User.id==str(user_id)))
        if target!='active': fail(404,'not_found')
        if r.state!='stopped' or pending(s,r.id): fail(409,'image_unavailable')
        s.merge(ImageAccess(image_id=r.id,user_id=str(user_id)))
        return out(request,{'shared':True})
    @app.delete(PREFIX+'/images/{rid}/share/{user_id}')
    def unshare_image(rid:UUID,user_id:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        capacity_lock(s); r=owned(s,identity[0].id,rid,'image')
        if image_in_use(s,r.id,str(user_id)): fail(409,'image_in_use')
        row=s.get(ImageAccess,(r.id,str(user_id)))
        if row: s.delete(row)
        return out(request,{'shared':False})
    @app.get(PREFIX+'/images/{rid}/scan')
    def image_scan(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,providers.podman.scan(authorized_image(s,identity[0].id,rid)))
    @app.post(PREFIX+'/networks',status_code=201)
    def create_network(body:NetworkCreate,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        row=TenantNetwork(owner_id=identity[0].id,name=body.name);s.add(row);s.flush()
        return out(request,{'id':row.id,'name':row.name,'mock':True})
    @app.get(PREFIX+'/networks')
    def networks(request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,[{'id':r.id,'name':r.name,'enabled':r.enabled,'mock':True} for r in s.scalars(select(TenantNetwork).where(TenantNetwork.owner_id==identity[0].id).limit(100))])
    @app.get(PREFIX+'/registry/search')
    def search_registry(request:Request,q:str=Query('',max_length=100),identity=Depends(current)):
        return out(request,providers.podman.registry_search(q))
    @app.get(PREFIX+'/registry/tags')
    def registry_tags(request:Request,reference:str=Query(...,max_length=100),identity=Depends(current)):
        return out(request,providers.podman.registry_tags(reference))
    def add_resource_routes(kind,path,actions):
        def listing(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(current),s:Session=Depends(db, scope="function")):
            q=image_query(identity[0].id) if kind=='image' else select(Resource).where(Resource.owner_id==identity[0].id,Resource.kind==kind,Resource.state!='deleted')
            rows=s.scalars(q.order_by(Resource.created_at,Resource.id).offset(offset).limit(limit))
            return out(request,[public(r) for r in rows])
        def detail(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
            return out(request,public(authorized_image(s,identity[0].id,rid) if kind=='image' else owned(s,identity[0].id,rid,kind)))
        app.add_api_route(PREFIX+path,listing,methods=['GET'],name=kind+'_list')
        app.add_api_route(PREFIX+path+'/{rid}',detail,methods=['GET'],name=kind+'_detail')
        if kind!='dockerfile':
            def delete(rid:UUID,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
                return out(request,job_view(action_job(s,identity[0].id,rid,kind,'delete',key)))
            app.add_api_route(PREFIX+path+'/{rid}',delete,methods=['DELETE'],status_code=202,name=kind+'_delete')
        for op in actions:
            def make(operation):
                def act(rid:UUID,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
                    return out(request,job_view(action_job(s,identity[0].id,rid,kind,operation,key)))
                return act
            app.add_api_route(PREFIX+path+'/{rid}/'+op,make(op),methods=['POST'],status_code=202,name=kind+'_'+op)
        if kind in {'vm','container'}:
            def metrics(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
                r=owned(s,identity[0].id,rid,kind);return out(request,{'id':r.id,**(providers.virtualization if kind=='vm' else providers.podman).metrics(r)})
            app.add_api_route(PREFIX+path+'/{rid}/metrics',metrics,methods=['GET'],name=kind+'_metrics')
    add_resource_routes('vm','/vms',['start','shutdown','force-stop','restart','pause','resume'])
    add_resource_routes('container','/containers',['start','stop','restart','pause','resume'])
    add_resource_routes('image','/images',[])
    add_resource_routes('dockerfile','/dockerfiles',[])
    def queue_configuration(s,owner,rid,body,key):
        # The owner row is locked by current(); capacity and resource locks serialize reservations.
        capacity_lock(s)
        changes=body.model_dump(exclude_none=True)
        hardware={k:v for k,v in changes.items() if k!='name'}
        if not hardware: fail(422,'configuration_fields_required')
        fp=fingerprint('configure',[str(rid),changes])
        old=prior(s,owner,key,fp)
        if old: return old
        r=owned(s,owner,rid,'vm')
        s.refresh(r,with_for_update=True)
        if pending(s,r.id) or r.state!='stopped': fail(409,'vm_must_be_idle_and_stopped')
        config={**r.config,**hardware}
        if config['disk_gib']<r.config['disk_gib']: fail(422,'disk_shrink_forbidden')
        if not validate(s,config,False): fail(422,'invalid_template_configuration')
        old_alloc=allocation('vm',r.config);new_alloc=allocation('vm',config)
        reserved={k:max(v,old_alloc[k]) for k,v in new_alloc.items()}
        if not check_capacity(s,owner,{k:v-old_alloc[k] for k,v in reserved.items()},providers.host): fail(409,'quota_exceeded')
        if not providers.billing.authorize(s,owner,{"resource_type":"vm","allocation":new_alloc,"operation":"configure"}): fail(409,'insufficient_balance')
        s.merge(Reservation(resource_id=r.id,allocation=reserved))
        return enqueue(s,owner,r,'configure',key,fp,payload=changes)

    @app.patch(PREFIX+'/vms/{rid}')
    def rename_vm(rid:UUID,body:VMUpdate,request:Request,response:Response,key:str|None=Header(None,alias='Idempotency-Key',min_length=8,max_length=100,pattern=r'^[a-zA-Z0-9_.:-]+$'),identity=Depends(current),s:Session=Depends(db, scope="function")):
        owner=identity[0].id
        if any(v is not None for v in (body.vcpu,body.ram_mib,body.disk_gib)):
            if key is None: fail(422,'idempotency_key_required')
            j=queue_configuration(s,owner,rid,body,key)
            response.status_code=202
            return out(request,job_view(j))
        if body.name is None: fail(422,'configuration_fields_required')
        capacity_lock(s);r=owned(s,owner,rid,'vm');s.refresh(r,with_for_update=True)
        if pending(s,r.id): fail(409,'operation_in_progress')
        r.name=body.name
        return out(request,public(r))

    @app.post(PREFIX+'/vms/{rid}/configure',status_code=202)
    def configure_vm(rid:UUID,body:VMUpdate,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,job_view(queue_configuration(s,identity[0].id,rid,body,key)))

    @app.post(PREFIX+'/vms/{rid}/disk/expand',status_code=202)
    def expand_disk(rid:UUID,body:DiskExpand,request:Request,key=Depends(key_header),identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,job_view(queue_configuration(s,identity[0].id,rid,VMUpdate(disk_gib=body.disk_gib),key)))
    @app.get(PREFIX+'/vms/{rid}/network')
    def vm_network(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,providers.network.describe(s,owned(s,identity[0].id,rid,'vm')))
    @app.get(PREFIX+'/vms/{rid}/usage')
    def vm_usage(rid:UUID,request:Request,params=Depends(page_params),identity=Depends(current),s:Session=Depends(db, scope="function")):
        r=owned(s,identity[0].id,rid,'vm')
        rows,info=page(s,select(UsageEvent).where(UsageEvent.resource_id==r.id,UsageEvent.owner_id==identity[0].id).order_by(UsageEvent.occurred_at.desc(),UsageEvent.id.desc()),params)
        return paged(request,out,[{'event_id':e.id,'event_type':e.event_type,'occurred_at':utc(e.occurred_at)} for e in rows],info)
    @app.get(PREFIX+'/containers/{rid}/logs')
    def logs(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,providers.podman.logs(owned(s,identity[0].id,rid,'container')))
    def remote_ticket(s,identity,rid,kind,method):
        u,auth=identity;r=owned(s,u.id,rid,kind)
        if kind=='vm' and method not in ({'ssh','vnc'} if r.config.get('access_method')=='both' else {r.config.get('access_method','ssh')}): fail(403,'access_method_forbidden')
        if not providers.remote.authorize(r,method): fail(409,'remote_unavailable')
        if not check_capacity(s,u.id,{'remote_sessions':1},providers.host): fail(409,'quota_exceeded')
        token=secrets.token_urlsafe(32); row=RemoteSession(owner_id=u.id,resource_id=r.id,auth_session_id=auth.id,method=method,ticket_hash=digest(token),expires_at=now()+60);s.add(row);s.flush()
        return {'id':row.id,'ticket':token,'expires_at':utc(row.expires_at),'mock':True,'gateway_available':False}
    def add_remote(path,kind,method):
        def create(rid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
            return out(request,remote_ticket(s,identity,rid,kind,method))
        app.add_api_route(PREFIX+path,create,methods=['POST'],status_code=201,name=method+'_session')
    add_remote('/vms/{rid}/ssh/session','vm','ssh');add_remote('/vms/{rid}/vnc/session','vm','vnc');add_remote('/containers/{rid}/terminal/session','container','terminal')
    def own_session(s,identity,sid):
        row=s.scalar(select(RemoteSession).where(RemoteSession.id==str(sid),RemoteSession.owner_id==identity[0].id,RemoteSession.auth_session_id==identity[1].id).with_for_update())
        if not row: fail(404,'not_found')
        return row
    @app.post(PREFIX+'/sessions/{sid}/mock-consume')
    def consume(sid:UUID,body:TicketConsume,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        import hmac
        row=own_session(s,identity,sid);t=now()
        if row.revoked_at is not None or row.consumed_at is not None or row.expires_at<=t or not hmac.compare_digest(row.ticket_hash,digest(body.ticket)): fail(409,'invalid_ticket')
        r=owned(s,identity[0].id,row.resource_id)
        if not providers.remote.authorize(r,row.method): fail(409,'remote_unavailable')
        row.consumed_at=row.started_at=row.last_activity=t
        return out(request,remote_view(row,utc))
    @app.post(PREFIX+'/sessions/{sid}/mock-heartbeat')
    def heartbeat(sid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        row=own_session(s,identity,sid);t=now()
        if row.started_at is None or row.revoked_at is not None or row.last_activity<=t-120: fail(409,'session_inactive')
        if not providers.remote.authorize(owned(s,identity[0].id,row.resource_id),row.method): fail(409,'remote_unavailable')
        row.last_activity=t;return out(request,remote_view(row,utc))
    @app.get(PREFIX+'/sessions')
    def sessions(request:Request,params=Depends(page_params),identity=Depends(current),s:Session=Depends(db, scope="function")):
        rows,info=page(s,select(RemoteSession).where(RemoteSession.owner_id==identity[0].id).order_by(RemoteSession.expires_at.desc(),RemoteSession.id.desc()),params)
        return paged(request,out,[remote_view(r,utc) for r in rows],info)
    @app.delete(PREFIX+'/sessions/{sid}')
    def revoke_session(sid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        r=own_session(s,identity,sid);close(r,'user_disconnected');return out(request,{'revoked':True,**remote_view(r,utc)})
    @app.get(PREFIX+'/jobs')
    def jobs(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(current),s:Session=Depends(db, scope="function")):
        return out(request,[job_view(j) for j in s.scalars(select(Job).where(Job.owner_id==identity[0].id).order_by(Job.created_at.desc(),Job.id).offset(offset).limit(limit))])
    def owned_job(s,owner,jid):
        j=s.scalar(select(Job).where(Job.id==str(jid),Job.owner_id==owner))
        if not j: fail(404,'not_found')
        return j
    @app.get(PREFIX+'/jobs/{jid}')
    def job(jid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        j=owned_job(s,identity[0].id,jid)
        return out(request,{**job_view(j),'events':[{'state':e.state,'timestamp':utc(e.timestamp)} for e in s.scalars(select(JobEvent).where(JobEvent.job_id==j.id).order_by(JobEvent.timestamp))]})
    @app.post(PREFIX+'/jobs/{jid}/cancel')
    def cancel(jid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        capacity_lock(s);j=owned_job(s,identity[0].id,jid)
        if j.state!='pending' or j.system_action: fail(409,'not_cancellable')
        r=s.get(Resource,j.resource_id)
        if r: cancel_reservation(s,r,j)
        finish(s,j,'cancelled');return out(request,job_view(j))
    @app.get(PREFIX+'/notifications')
    def notifications(request:Request,params=Depends(page_params),identity=Depends(current),s:Session=Depends(db, scope="function")):
        rows,info=page(s,select(Notification).where(Notification.owner_id==identity[0].id).order_by(Notification.created_at.desc(),Notification.id.desc()),params)
        return paged(request,out,[{'id':n.id,'code':n.code,'job_id':n.job_id,'acknowledged':n.acknowledged,'created_at':utc(n.created_at)} for n in rows],info)
    @app.post(PREFIX+'/notifications/{nid}/acknowledge')
    def acknowledge(nid:UUID,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        n=s.scalar(select(Notification).where(Notification.id==str(nid),Notification.owner_id==identity[0].id))
        if not n: fail(404,'not_found')
        n.acknowledged=True;return out(request,{'acknowledged':True})
    @app.get(PREFIX+'/metrics')
    def metrics(request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        q=s.get(Quota,identity[0].id);return out(request,{'allocated':usage(s,identity[0].id),'quota':{k:getattr(q,k) for k in QUOTA_FIELDS},'mock':True})
    @app.get(PREFIX+'/activity')
    def activity(request:Request,params=Depends(page_params),identity=Depends(current),s:Session=Depends(db, scope="function")):
        rows,info=page(s,select(Job).where(Job.owner_id==identity[0].id).order_by(Job.created_at.desc(),Job.id.desc()),params)
        return paged(request,out,[{'id':j.id,'state':j.state,'operation':j.operation,'created_at':utc(j.created_at)} for j in rows],info)
    def add_billing(view):
        def billing(request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
            return out(request,providers.billing.view(s,identity[0].id,view))
        def history(request:Request,params=Depends(page_params),identity=Depends(current),s:Session=Depends(db, scope="function")):
            result=providers.billing.view(s,identity[0].id,view,*params)
            info=result.pop('pagination')
            return paged(request,out,result,info)
        app.add_api_route(PREFIX+'/billing/'+view,history if view in {'usage','transactions'} else billing,methods=['GET'],name='billing_'+view,response_model={'wallet':WalletResponse,'pricing':PlansResponse}.get(view))
    for view in ['wallet','pricing','usage','transactions','summary']: add_billing(view)
    @app.get(PREFIX+'/admin/resources')
    def resources(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(permission('resource.manage_all')),s:Session=Depends(db, scope="function")):
        # Never return user Dockerfile content or guest configuration across tenants.
        return out(request,[{'id':r.id,'owner_id':r.owner_id,'kind':r.kind,'name':r.name,'state':r.state} for r in s.scalars(select(Resource).order_by(Resource.id).offset(offset).limit(limit))])
    @app.get(PREFIX+'/admin/security')
    def security(request:Request,params=Depends(page_params),identity=Depends(permission('security.read')),s:Session=Depends(db, scope="function")):
        rows,info=page(s,select(SecurityEvent).order_by(SecurityEvent.timestamp.desc(),SecurityEvent.id.desc()),params)
        return paged(request,out,[{'request_id':e.request_id,'code':e.code,'actor_id':e.actor_id,'timestamp':utc(e.timestamp)} for e in rows],info)

    @app.post(PREFIX+'/billing/estimate',response_model=EstimateResponse)
    def estimate(body:Estimate,request:Request,identity=Depends(current),s:Session=Depends(db, scope="function")):
        try: result=providers.billing.estimate(s,body)
        except ValueError: fail(409,'pricing_version_changed')
        return out(request,result)
    @app.get(PREFIX+'/admin/users/{user_id}/billing')
    def admin_wallet(user_id:UUID,request:Request,params=Depends(page_params),identity=Depends(permission('billing.adjust')),s:Session=Depends(db, scope="function")):
        if not s.get(User,str(user_id)): fail(404,'not_found')
        return out(request,{k:providers.billing.view(s,str(user_id),k,*params) for k in ('wallet','summary','transactions','usage')})
    @app.post(PREFIX+'/admin/users/{user_id}/credits')
    def admin_credit(user_id:UUID,body:CreditChange,request:Request,key=Depends(key_header),identity=Depends(permission('billing.adjust')),s:Session=Depends(db, scope="function")):
        actor=identity[0];target=str(user_id);reauthorize(request,actor,body,'credit_adjust',target)
        target_role=s.scalar(select(User.role).where(User.id==target,User.status=='active').with_for_update())
        if target_role is None: fail(404,'not_found')
        if target_role!='user' or target==actor.id: fail(409,'admin_target_protected')
        try: result=providers.billing.credit(s,target,actor.id,body.amount_milli,body.reason,request.state.request_id,key)
        except ValueError: fail(409,'idempotency_conflict')
        s.add(AuditLog(actor_id=actor.id,target_id=target,action='credit_adjust',reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        if not result.get('replayed'): s.add(Notification(owner_id=target,code='credits_added'))
        return out(request,result)
    @app.get(PREFIX+'/admin/billing')
    def admin_billing(request:Request,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),identity=Depends(permission('billing.adjust')),s:Session=Depends(db, scope="function")):
        return out(request,{'mock':True,'pricing':providers.billing.view(s,identity[0].id,'pricing'),'transactions':providers.billing.admin_transactions(s,offset,limit),'transaction_scope':'synthetic posted credit/debit records'})
    @app.patch(PREFIX+'/admin/pricing/{resource_type}')
    def admin_pricing(resource_type:str,body:PricingChange,request:Request,identity=Depends(permission('billing.adjust')),s:Session=Depends(db, scope="function")):
        actor=identity[0];reauthorize(request,actor,body,'pricing_change',actor.id)
        if resource_type not in {'vm','container','image'}: fail(422,'invalid_resource_type')
        result=providers.billing.pricing(s,resource_type,body.rate_milli)
        s.add(AuditLog(actor_id=actor.id,target_id=actor.id,action='pricing_change:'+resource_type,reason=body.reason,request_id=request.state.request_id,result='succeeded'))
        return out(request,result)
    @app.patch(PREFIX+'/admin/pricing')
    def admin_pricing_plan(body:PricingPlanChange,request:Request,identity=Depends(permission('billing.adjust')),s:Session=Depends(db, scope="function")):
        return admin_pricing(body.resource_type,body,request,identity,s)
    @app.get(PREFIX+'/admin/infrastructure')
    def infrastructure(request:Request,identity=Depends(permission('resource.manage_all')),s:Session=Depends(db, scope="function")):
        return out(request,{'mock':True,'capacity':providers.host.capacity(),'allocated':usage(s)})
    @app.get(PREFIX+'/admin/users/{user_id}/cleanup-status')
    def cleanup_status(user_id:UUID,request:Request,identity=Depends(permission('resource.manage_all')),s:Session=Depends(db, scope="function")):
        if not s.get(User,str(user_id)): fail(404,'not_found')
        jobs=list(s.scalars(select(Job).where(Job.owner_id==str(user_id),Job.system_action.is_(True)).order_by(Job.created_at.desc()).limit(100)))
        remaining=list(s.scalars(select(Resource).where(Resource.owner_id==str(user_id),Resource.kind.in_(['vm','container','image']),Resource.state!='deleted')))
        status='in_progress' if any(j.state in {'pending','running'} for j in jobs) else ('complete' if not remaining else ('requires_attention' if any(j.state=='failed' for j in jobs) else 'pending'))
        return out(request,{'mock':True,'status':status,'jobs':[job_view(j) for j in jobs],'remaining_resources':[{'id':r.id,'kind':r.kind,'state':r.state} for r in remaining],'allocated':usage(s,str(user_id)),'physical_cleanup_available':False})
