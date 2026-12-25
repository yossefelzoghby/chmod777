"""Original portal integration, using Task 5 authentication and a private laptop worker.
Development-only. Local VM state and CT consumption are session-scoped.
"""
import functools
from integration.admission import within_quota
import asyncio, hmac, os, secrets, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from aiohttp import ClientError, ClientSession, UnixConnector, ClientTimeout, WSMsgType
from integration.console_connect import connect_authorized_ssh, ConsoleSetupEnded
from fastapi import Depends, Request, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from decimal import Decimal
from backend.database.models import Resource
from backend.database.models import User, Quota, MockWallet, AuthSession, AuditLog, SecurityEvent
from backend.security.crypto import digest
from billing.pricing import make_v1_policy
from integration.laptop import IDS
from integration.guest_password import hash_guest_password
from provisioning.windows.identity import validate_computer_name, validate_windows_username
from provisioning.windows.unattend import validate_custom_password
from provisioning.cloud_init.generator import validate_hostname, validate_username

PREFIX="/api/v1/portal"
POLICY=make_v1_policy()
REV={v:k for k,v in IDS.items()}
ZERO=dict(cpu=0,ram_mib=0,disk_gib=0,resources=0)
def iso(t=None): return datetime.fromtimestamp(time.time() if t is None else t,timezone.utc).isoformat()
def pricing():
    return dict(version=POLICY.version,paused_compute=True,stopped_storage=True,
        **{k:dict(cpu=float(r.cpu_ct_per_hour),ram=float(r.ram_ct_per_gib_hour),disk=float(r.storage_ct_per_gib_hour)) for k,r in POLICY.rates.items()})
def quota(q): return dict(cpu=q.vcpu,ram_mib=q.ram_mib,disk_gib=q.disk_gib,resources=q.vms+q.containers) if q else ZERO.copy()
def user_view(s,u):
    wallet=s.get(MockWallet,u.id)
    logged=sum(max(0,min(a.ended_at or time.time(),a.last_activity+900,a.started_at+28800)-a.started_at) for a in s.scalars(select(AuthSession).where(AuthSession.user_id==u.id)))
    return dict(dashboard_session_seconds=int(logged),user_id=u.id,username=u.username,email=u.email or "",role=u.role,status=u.status,last_login=iso(u.last_login) if u.last_login else "",
                balance=wallet.balance_milli/1000 if wallet else 0,quota=quota(s.get(Quota,u.id)))
def vm_view(v):
    return dict(resource_id=v["id"],kind="vm",name=v["name"],os_id=IDS[v["os_id"]],state=v["state"],cpu=v["cpu"],ram_mib=v["ram_mib"],disk_gib=v["disk_gib"],network="isolated-offline",connection="both" if v.get("ssh") else "vnc",created_at=iso(v["created_at"]),updated_at=iso(),runtime_seconds=v["runtime_seconds"],cost=v["cost_ct"],rate=v["rate_ct_hour"])
def container_view(v):
    return dict(resource_id=v["id"],kind="container",name=v["name"],image=v["image"],state=v["state"],cpu=v["cpu"],ram_mib=v["ram_mib"],disk_gib=v["disk_gib"],network=v["network"],created_at=iso(v["created_at"]),updated_at=iso(),runtime_seconds=v["runtime_seconds"],cost=v["cost_ct"],rate=v["rate_ct_hour"])
def views(d):
    return [vm_view(v) for v in d["vms"]]+[container_view(v) for v in d.get("containers",[])]
def allocations(d):
    rs=views(d)
    return dict(cpu=sum(r["cpu"] for r in rs),ram_mib=sum(r["ram_mib"] for r in rs),disk_gib=sum(r["disk_gib"] for r in rs),resources=len(rs))
def register_portal(app,settings,db,current,permission,out,fail):
    sock=os.environ["CHMOD_RUNTIME_SOCKET"]
    operator=os.environ["CHMOD_LOCAL_OPERATOR_ID"]
    tickets={}
    sessions={}
    jobs={}
    metrics={}
    admission_lock=asyncio.Lock()
    def serialized(fn):
        @functools.wraps(fn)
        async def wrapped(*args,**kwargs):
            async with admission_lock:return await fn(*args,**kwargs)
        return wrapped
    async def runtime(owner,path,body=None):
        try:
            async with ClientSession(connector=UnixConnector(path=sock),timeout=ClientTimeout(total=1200),headers={"X-Owner":owner}) as c:
                async with c.request("GET" if body is None else "POST","http://localhost"+path,json=body) as response:
                    result=await response.json(content_type=None) if response.content_type=="application/json" else {}
                    if response.status>=400: fail(response.status,result.get("error","runtime_unavailable"))
                    return result
        except (OSError,TimeoutError,ClientError): fail(503,"runtime_unavailable")
    def is_operator(u): return u.role=="user" and u.id==operator
    def require_operator(u):
        if not is_operator(u): fail(403,"local_operator_only")
    def live_session(sid,uid):
        with app.state.sessions() as s:
            a=s.get(AuthSession,sid);u=s.get(User,uid);t=time.time()
            return bool(a and u and a.user_id==uid and u.status=="active" and a.ended_at is None and t-a.last_activity<settings.idle_seconds and t-a.started_at<settings.absolute_seconds)
    def wallet(s,u,view):
        balance=user_view(s,u)["balance"]; spent=view["spent"]
        return dict(balance=max(0,balance-spent),received=balance,spent=spent,arrears=max(0,spent-balance),storage_charge=0,transactions=[dict(transaction_id=v["id"],type="charge",amount=v["cost_ct"],state="settled",description="Local "+v.get("kind","vm")+" metering: "+v["name"],created_at=iso(v["created_at"])) for v in view.get("history",[]) if v["cost_ct"]>0])
    def session_view(s,u,a,request):
        csrf=request.cookies.get("__Host-chmod777_csrf","")
        if not csrf or not hmac.compare_digest(digest(csrf),a.csrf_hash): fail(401,"invalid_session")
        return dict(user=user_view(s,u),csrf_token=csrf,expires_at=iso(a.started_at+settings.absolute_seconds))
    async def watchdog():
        while True:
            await asyncio.sleep(2)
            data=None
            try:
                data=await runtime(operator,"/status")
                vs=data["vms"];cs=data.get("containers",[])
                for vid,metric in data.get("vm_metrics",{}).items():
                    if metric:
                        buf=metrics.setdefault(vid,[])
                        buf.append(metric)
                        del buf[:-120]
                with app.state.sessions() as s:
                    u=s.get(User,operator);q=s.get(Quota,operator);a=allocations(data)
                    allowed=bool(u and u.status=="active" and within_quota(q,data) and wallet(s,u,data)["balance"]>0)
                if not allowed:
                    for v in vs:
                        if v["state"] in ("running","paused"):await runtime(operator,"/vm/"+v["id"]+"/stop",{})
                    if any(c["state"] in ("running","paused") for c in cs):await runtime(operator,"/podman/stop-all",{})
            except Exception:
                if data:
                    try:
                        for v in data["vms"]:
                            if v["state"] in ("running","paused"):await runtime(operator,"/vm/"+v["id"]+"/stop",{})
                        await runtime(operator,"/podman/stop-all",{})
                    except Exception:pass
    @app.on_event("startup")
    async def start_guard(): app.state.portal_guard=asyncio.create_task(watchdog())
    @app.on_event("shutdown")
    async def stop_guard():
        app.state.portal_guard.cancel()
        await asyncio.gather(app.state.portal_guard,return_exceptions=True)
    @app.get(PREFIX+"/session")
    def session(request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        return out(request,session_view(s,*identity,request))
    @app.get(PREFIX+"/catalog")
    async def catalog(request:Request,identity=Depends(current)):
        data=await runtime(identity[0].id,"/status")
        rows=[]
        for r in data["catalog"]:
            oid=r["id"]
            if oid not in IDS: continue
            m=r["minimum"]; enabled=r["available"] and is_operator(identity[0]) and not data["busy"]
            rows.append(dict(id=IDS[oid],name=r["name"],version=r["version"],family="Windows" if oid.startswith("windows") else "BSD" if oid=="freebsd" else "Linux",logo=oid[:2],recommended="Local QCOW2 master",support=r["reason"] or "Isolated KVM guest",available=enabled,ssh=bool(r.get("ssh")),vnc=True,guest_password_mode=r.get("guest_password_mode","unsupported"),min_cpu=m["vcpu"],min_ram_mib=m["ram_mib"],min_disk_gib=m["disk_gib"]))
        return out(request,rows)
    @app.get(PREFIX+"/networks")
    def networks(request:Request,identity=Depends(current)):
        return out(request,[dict(network_id="isolated-offline",name="Isolated workload network",cidr="Restricted SSH or no network",status="available")])
    @app.get(PREFIX+"/overview")
    async def overview(request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        u=identity[0];data=await runtime(u.id,"/status");vs=[vm_view(v) for v in data["vms"]]
        h=data["host"]
        return out(request,dict(wallet=wallet(s,u,data),vms=vs,containers=[container_view(c) for c in data.get("containers",[])],images=len(data.get("images",[])),templates=len(data["catalog"]),sessions=sum(x["owner"]==u.id and x["state"]=="active" for x in sessions.values()),quota=quota(s.get(Quota,u.id)),allocated=allocations(data),metrics=metrics.get(vs[0]["resource_id"],[]) if vs else [],activity=activities(u.id),alerts=["Trusted local operator mode. Guest network access is restricted; no public ports.","VM disks and usage are retained until explicit deletion. "+h["podman"]],updated_at=iso(),estimated_hourly=sum(r["rate"] for r in views(data))))
    @app.get(PREFIX+"/vms")
    async def vms(request:Request,identity=Depends(current)):
        data=await runtime(identity[0].id,"/status")
        return out(request,[vm_view(v) for v in data["vms"]])
    @app.get(PREFIX+"/vms/{rid}")
    async def vm(rid:uuid.UUID,request:Request,identity=Depends(current)):
        data=await runtime(identity[0].id,"/status")
        v=next((v for v in data["vms"] if v["id"]==str(rid)),None)
        if not v: fail(404,"not_found")
        return out(request,vm_view(v))
    @app.post(PREFIX+"/vms")
    @serialized
    async def create(request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        u=identity[0];require_operator(u)
        b=await request.json();q=s.get(Quota,u.id)
        if not isinstance(b,dict) or b.get("os_id") not in REV or b.get("connection") not in ("vnc","ssh","both") or b.get("network")!="isolated-offline": fail(422,"isolated_vnc_required")
        cpu,ram,disk=(b.get(k) for k in ("vcpu","ram_mib","disk_gib"))
        if any(type(x) is not int or x<1 for x in (cpu,ram,disk)) or not q or q.vms<1 or cpu>q.vcpu or ram>q.ram_mib or disk>q.disk_gib: fail(422,"quota_exceeded")
        data=await runtime(u.id,"/status")
        if wallet(s,u,data)["balance"]<=0: fail(409,"insufficient_balance")
        a=allocations(data)
        if not within_quota(q,data,kind="vm",cpu=cpu,ram=ram,disk=disk):fail(409,"quota_exceeded")
        oid=REV[b["os_id"]]
        selected=next((r for r in data["catalog"] if r["id"]==oid),None)
        if not selected or not selected["available"]:fail(409,"template_unavailable")
        mode=selected.get("guest_password_mode","unsupported")
        password=b.pop("password",None)
        identity=dict(connection=b["connection"],hostname=b.get("hostname"),username=b.get("guest_username"))
        if oid=="windows-11":
            if identity["connection"]!="vnc":fail(422,"windows_vnc_required")
            if mode!="automatic":fail(503,"windows_password_provisioning_unavailable")
            try:
                identity["hostname"]=validate_computer_name(identity["hostname"])
                identity["username"]=validate_windows_username(identity["username"])
                validate_custom_password(password,identity["username"])
            except ValueError:fail(422,"invalid_windows_identity_or_password")
            identity["windows_password"]=password
            password=None
        else:
            if identity["connection"] in ("ssh","both") or mode=="automatic":
                try:
                    validate_hostname(identity["hostname"])
                    validate_username(identity["username"])
                except ValueError:fail(422,"invalid_guest_identity")
            if mode=="automatic":
                try:identity["desktop_password_hash"]=await asyncio.to_thread(hash_guest_password,password)
                except ValueError:fail(422,"guest_password_invalid")
                except RuntimeError:fail(503,"guest_password_provisioning_unavailable")
                finally:password=None
            elif password is not None and password!="":
                fail(422,"guest_password_not_supported_by_template")
        try:
            data=await runtime(u.id,"/create",dict(os_id=oid,name=b.get("name"),cpu=cpu,ram_mib=ram,disk_gib=disk,identity=identity))
        finally:
            identity.pop("windows_password",None)
        jid=str(uuid.uuid4());jobs[jid]=dict(owner=u.id,job_id=jid,name="Create VM",state="succeeded",progress=100,resource_id=data["resource_id"],created_at=iso(),message="QEMU started")
        return out(request,{"job_id":jid})
    @app.post(PREFIX+"/vms/{rid}/actions/{action}")
    @serialized
    async def action(rid:uuid.UUID,action:str,request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        u=identity[0];require_operator(u)
        if action not in {"start","stop","delete","shutdown","pause","resume","restart"}: fail(409,"action_not_available")
        if action in ("start","resume","restart"):
            d=await runtime(u.id,"/status")
            if not within_quota(s.get(Quota,u.id),d):fail(409,"quota_exceeded")
            if wallet(s,u,d)["balance"]<=0:fail(409,"insufficient_balance")
        await runtime(u.id,"/vm/"+str(rid)+"/"+action,{})
        jid=str(uuid.uuid4());jobs[jid]=dict(owner=u.id,job_id=jid,name=action+" VM",state="succeeded",progress=100,resource_id=str(rid),created_at=iso(),message="Runtime confirmed")
        return out(request,{"job_id":jid})
    def activities(owner):
        return [dict(event_id=j["job_id"],actor=owner,action=j["name"],target=j.get("resource_id"),result=j["state"],occurred_at=j["created_at"]) for j in jobs.values() if j["owner"]==owner][-100:]
    @app.get(PREFIX+"/activity")
    def activity(request:Request,identity=Depends(current)):
        return out(request,activities(identity[0].id))
    @app.get(PREFIX+"/metrics")
    async def metric_list(request:Request,rid:str="",identity=Depends(current)):
        d=await runtime(identity[0].id,"/status")
        if not d["vms"]:return out(request,[])
        vid=rid or d["vms"][0]["id"]
        if not any(v["id"]==vid for v in d["vms"]):return out(request,[])
        return out(request,metrics.get(vid,[]))
    @app.get(PREFIX+"/jobs")
    def joblist(request:Request,identity=Depends(current)): return out(request,[{k:v for k,v in j.items() if k!="owner"} for j in jobs.values() if j["owner"]==identity[0].id][-100:])
    @app.get(PREFIX+"/pricing")
    def prices(request:Request,identity=Depends(current)): return out(request,pricing())
    @app.get(PREFIX+"/wallet")
    async def funds(request:Request,identity=Depends(current),s=Depends(db, scope="function")): return out(request,wallet(s,identity[0],await runtime(identity[0].id,"/status")))
    @app.get(PREFIX+"/usage")
    async def usage(request:Request,identity=Depends(current)):
        d=await runtime(identity[0].id,"/status")
        return out(request,[dict(event_id=v["id"],resource_id=v["id"],resource_name=v["name"],resource_type=v.get("kind","vm"),event_type="local_runtime",billable_seconds=v["runtime_seconds"],duration_seconds=v["runtime_seconds"],pricing_version=POLICY.version,cost=v["cost_ct"],occurred_at=iso(v["created_at"])) for v in d["history"]])
    @app.get(PREFIX+"/sessions")
    def history(request:Request,identity=Depends(current)):
        return out(request,[{**{k:v for k,v in x.items() if k not in {"owner","auth","started","ended"}}, "duration_seconds":int((x.get("ended",time.time())-x["started"]))} for x in sessions.values() if x["owner"]==identity[0].id])
    async def issue_common(rid,request,identity,s,kind):
        u,a=identity;require_operator(u)
        q=s.get(Quota,u.id)
        if not q or q.remote_sessions<1:fail(403,"remote_session_quota")
        b=await request.json();method=b.get("kind")
        if (kind=="vm" and method not in ("ssh","vnc")) or (kind=="container" and method!="terminal"):fail(422,"invalid_console")
        data=await runtime(u.id,"/status")
        v=next((c for c in data["vms"] if c["id"]==str(rid)),None) if kind=="vm" else next((c for c in data.get("containers",[]) if c["id"]==str(rid)),None)
        if not v or v["id"]!=str(rid) or v["state"]!="running":fail(409,"resource_not_running")
        hostkey=""
        if method=="ssh":
            if not v.get("ssh"):fail(409,"ssh_not_provisioned")
        for key,record in list(tickets.items()):
            if record["expiry"]<=time.monotonic():tickets.pop(key,None)
        active=sum(x["owner"]==u.id and x["state"]=="active" for x in sessions.values())+sum(x["owner"]==u.id for x in tickets.values())
        if active>=q.remote_sessions:fail(409,"remote_session_quota")
        sid=str(uuid.uuid4());token=secrets.token_urlsafe(32)
        tickets[sid]=dict(hash=digest(token),owner=u.id,auth=a.id,rid=str(rid),name=v["name"],method=method,hostkey=hostkey,expiry=time.monotonic()+25)
        return out(request,dict(session_id=sid,ticket=token,endpoint="/api/v1/console/live/"+sid,expires_at=iso(time.time()+25)))
    @app.post(PREFIX+"/vms/{rid}/console")
    async def issue_vm(rid:uuid.UUID,request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        return await issue_common(rid,request,identity,s,"vm")
    @app.post(PREFIX+"/containers/{rid}/console")
    async def issue_container(rid:uuid.UUID,request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        return await issue_common(rid,request,identity,s,"container")
    @app.post(PREFIX+"/sessions/{sid}/terminate")
    def terminate(sid:uuid.UUID,request:Request,identity=Depends(current)):
        key=str(sid);r=sessions.get(key) or tickets.get(key)
        if not r or r["owner"]!=identity[0].id: fail(404,"not_found")
        tickets.pop(key,None)
        if key in sessions: sessions[key].update(state="revoked",ended=time.time(),ended_at=iso())
        return out(request,{"revoked":True})
    @app.websocket("/api/v1/console/live/{sid}")
    async def console(ws:WebSocket,sid:str):
        protocols=ws.headers.get("sec-websocket-protocol","").split(",")
        protocols=[p.strip() for p in protocols]
        r=tickets.get(sid);cookie=ws.cookies.get("__Host-chmod777_session","")
        if not r or not cookie or ws.headers.get("origin")!=settings.origin or len(protocols)!=2 or protocols[0]!="binary" or not protocols[1].startswith("ticket.") or not hmac.compare_digest(digest(protocols[1][7:]),r["hash"]) or time.monotonic()>r["expiry"]:
            await ws.close(code=1008);return
        with app.state.sessions() as s:
            a=s.get(AuthSession,r["auth"])
            valid=bool(a and hmac.compare_digest(a.token_hash,digest(cookie)))
        if not valid or not live_session(r["auth"],r["owner"]): await ws.close(code=1008);return
        tickets.pop(sid,None)
        sessions[sid]=dict(session_id=sid,owner=r["owner"],auth=r["auth"],resource_id=r["rid"],resource_name=r["name"],kind=r["method"],state="active",started=time.time(),connected_at=iso(),last_activity=iso())
        tasks=[]
        remote=None
        async def authorized():
            return sessions[sid]["state"]=="active" and await asyncio.to_thread(live_session,r["auth"],r["owner"])
        try:
            async with ClientSession(connector=UnixConnector(path=sock),headers={"X-Owner":r["owner"],"X-SSH-Host-Key":r["hostkey"]}) as c:
                async def open_remote():
                    return await c.ws_connect("http://localhost/"+r["method"]+"/"+r["rid"],protocols=("binary",),max_msg_size=1024*1024)
                if r["method"]=="ssh":
                    # Accept the authorized browser immediately; slow SSH key exchange
                    # must not block the HTTP WebSocket upgrade.
                    remote=await connect_authorized_ssh(ws,open_remote,authorized)
                else:
                    remote=await open_remote()
                try:
                    if not await authorized():
                        await ws.close(code=1008)
                        return
                    if r["method"]=="ssh":
                        await ws.send_json({"type":"authorized"})
                    else:
                        await ws.accept(subprotocol="binary")
                    async def to_browser():
                        async for msg in remote:
                            if msg.type!=WSMsgType.BINARY: break
                            await ws.send_bytes(msg.data)
                    async def to_guest():
                        while True:
                            msg=await ws.receive()
                            if msg["type"]=="websocket.disconnect":break
                            data=msg.get("bytes")
                            sessions[sid]["last_activity"]=iso()
                            if data is not None and len(data)<=1024*1024:await remote.send_bytes(data)
                            elif r["method"]!="vnc" and isinstance(msg.get("text"),str) and len(msg["text"])<256:await remote.send_str(msg["text"])
                            else:break
                    async def guard():
                        while await authorized():
                            await asyncio.sleep(1)
                    tasks=[asyncio.create_task(f()) for f in (to_browser,to_guest,guard)]
                    await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks: task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
                    await remote.close()
        except (OSError,ClientError,WebSocketDisconnect,ConsoleSetupEnded) as exc:
            if r["method"]=="ssh":
                print("SSH console setup ended:",type(exc).__name__,"status:",getattr(exc,"status","-"),flush=True)
        finally:
            for task in tasks: task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            sessions[sid].update(state="ended",ended=time.time(),ended_at=iso())
            try: await ws.close()
            except RuntimeError: pass
    def new_job(owner,name,rid=None):
        jid=str(uuid.uuid4())
        jobs[jid]=dict(owner=owner,job_id=jid,name=name,state="succeeded",progress=100,resource_id=rid,created_at=iso(),message="Runtime confirmed")
        return jid
    @app.get(PREFIX+"/containers")
    async def containers(request:Request,identity=Depends(current)):
        d=await runtime(identity[0].id,"/status")
        return out(request,[container_view(v) for v in d.get("containers",[])])
    @app.get(PREFIX+"/containers/{rid}")
    async def container(rid:uuid.UUID,request:Request,identity=Depends(current)):
        d=await runtime(identity[0].id,"/status")
        v=next((c for c in d.get("containers",[]) if c["id"]==str(rid)),None)
        if not v:fail(404,"not_found")
        return out(request,container_view(v))
    @app.post(PREFIX+"/containers")
    @serialized
    async def create_container(request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        u=identity[0];require_operator(u);q=s.get(Quota,u.id)
        b=await request.json()
        try:
            cpu=Decimal(str(b["cpu"]));ram=b["ram_mib"];disk=b["disk_gib"]
            valid=cpu.is_finite() and 0.25<=cpu<=8 and type(ram) is int and 128<=ram<=16384 and type(disk) is int and 1<=disk<=200
        except (KeyError,TypeError,ValueError,ArithmeticError):valid=False
        if not valid or not q:fail(422,"invalid_allocation")
        d=await runtime(u.id,"/status");a=allocations(d)
        if not within_quota(q,d,kind="container",cpu=cpu,ram=ram,disk=disk):fail(409,"quota_exceeded")
        if wallet(s,u,d)["balance"]<=0:fail(409,"insufficient_balance")
        if b.get("source")!="existing":fail(422,"pull_or_build_image_first")
        r=await runtime(u.id,"/podman/create",b)
        return out(request,{"job_id":new_job(u.id,"Create container",r["resource_id"])})
    @app.post(PREFIX+"/containers/{rid}/actions/{action}")
    @serialized
    async def container_action(rid:uuid.UUID,action:str,request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        u=identity[0];require_operator(u)
        if action not in ("start","stop","restart","pause","resume","delete"):fail(422,"unsupported_action")
        d=await runtime(u.id,"/status")
        if not any(v["id"]==str(rid) for v in d.get("containers",[])):fail(404,"not_found")
        if action in ("start","restart","resume"):
            if not within_quota(s.get(Quota,u.id),d):fail(409,"quota_exceeded")
            if wallet(s,u,d)["balance"]<=0:fail(409,"insufficient_balance")
        await runtime(u.id,"/podman/action",dict(id=str(rid),action=action))
        return out(request,{"job_id":new_job(u.id,action+" container",str(rid))})
    @app.get(PREFIX+"/containers/{rid}/logs")
    async def logs(rid:uuid.UUID,request:Request,identity=Depends(current)):
        require_operator(identity[0])
        r=await runtime(identity[0].id,"/podman/logs",dict(id=str(rid)))
        return out(request,[dict(time=iso(),message=line) for line in r["lines"]])
    @app.get(PREFIX+"/images")
    async def images(request:Request,identity=Depends(current)):
        d=await runtime(identity[0].id,"/status")
        return out(request,d.get("images",[]))
    @app.get(PREFIX+"/registry/search")
    async def registry(request:Request,q:str="",identity=Depends(current)):
        require_operator(identity[0])
        return out(request,(await runtime(identity[0].id,"/podman/registry",dict(q=q)))["results"])
    background=set()
    def enqueue(u,a,name,operation,payload):
        jid=str(uuid.uuid4())
        jobs[jid]=dict(owner=u.id,job_id=jid,name=name,state="pending",progress=0,created_at=iso(),message="Waiting for private worker")
        uid,sid=u.id,a.id
        async def run():
            try:
                if not await asyncio.to_thread(live_session,sid,uid):raise RuntimeError("session ended")
                jobs[jid].update(state="running",progress=20,message="Executing in rootless Podman")
                await runtime(uid,"/podman/"+operation,payload)
                jobs[jid].update(state="succeeded",progress=100,message="Runtime completed; inspect scan result before launch")
            except Exception as exc:
                jobs[jid].update(state="failed",message=str(getattr(exc,"detail","Runtime operation failed"))[:200])
        t=asyncio.create_task(run());background.add(t);t.add_done_callback(background.discard)
        return jid
    @app.post(PREFIX+"/images/pull")
    async def pull(request:Request,identity=Depends(current)):
        require_operator(identity[0]);b=await request.json()
        ref=str(b.get("name",""))+":"+str(b.get("tag",""))
        return out(request,{"job_id":enqueue(*identity,"Pull image","pull",dict(reference=ref))})
    @app.post(PREFIX+"/images/build")
    async def build(request:Request,identity=Depends(current),s=Depends(db, scope="function")):
        require_operator(identity[0]);b=await request.json()
        rid=b.get("file_id")
        r=s.scalar(select(Resource).where(Resource.id==rid,Resource.owner_id==identity[0].id,Resource.kind=="dockerfile",Resource.state!="deleted"))
        if not r:fail(404,"not_found")
        ref=str(b.get("name",""))+":"+str(b.get("tag",""))
        return out(request,{"job_id":enqueue(*identity,"Build image","build",dict(reference=ref,content=r.config["content"]))})
    @app.delete(PREFIX+"/images")
    async def remove_image(request:Request,reference:str,identity=Depends(current)):
        require_operator(identity[0])
        await runtime(identity[0].id,"/podman/remove",dict(reference=reference))
        return out(request,{"job_id":new_job(identity[0].id,"Remove image")})
    @app.get(PREFIX+"/admin/users")
    async def users(request:Request,identity=Depends(permission("user.read")),s=Depends(db, scope="function")):
        d=await runtime(operator,"/status");rows=[]
        for u in s.scalars(select(User).order_by(User.username).limit(100)):
            record=user_view(s,u)
            if u.id==operator:
                record.update(balance=wallet(s,u,d)["balance"],vm_count=len(d["vms"]),container_count=len(d.get("containers",[])))
            else:record.update(vm_count=0,container_count=0)
            rows.append(record)
        return out(request,rows)
    @app.get(PREFIX+"/admin/users/{uid}")
    async def admin_user(uid:uuid.UUID,request:Request,identity=Depends(permission("user.read")),s=Depends(db, scope="function")):
        u=s.get(User,str(uid))
        if not u: fail(404,"not_found")
        d=await runtime(u.id,"/status")
        return out(request,dict(user=user_view(s,u),resources=views(d),wallet=wallet(s,u,d),sessions=[{**{k:v for k,v in x.items() if k not in {"owner","auth","started","ended"}}, "duration_seconds":int(x.get("ended",time.time())-x["started"])} for x in sessions.values() if x["owner"]==u.id],activity=activities(u.id),usage=[dict(event_id=v["id"],resource_id=v["id"],resource_name=v["name"],resource_type=v.get("kind","vm"),event_type="local_runtime",billable_seconds=v["runtime_seconds"],duration_seconds=v["runtime_seconds"],pricing_version=POLICY.version,cost=v["cost_ct"],occurred_at=iso(v["created_at"])) for v in d["history"]],jobs=[{k:v for k,v in j.items() if k!="owner"} for j in jobs.values() if j["owner"]==u.id][-100:]))
    @app.get(PREFIX+"/admin/overview")
    async def admin_overview(request:Request,identity=Depends(permission("user.read")),s=Depends(db, scope="function")):
        users=list(s.scalars(select(User)))
        d=await runtime(operator,"/status")
        return out(request,dict(users=len(users),active=sum(u.status=="active" for u in users),inactive=sum(u.status=="inactive" for u in users),deleted=sum(u.status=="deleted" for u in users),running=sum(v["state"]=="running" for v in views(d)),issued=sum(user_view(s,u)["balance"] for u in users),spent=d["spent"],failed_auth=sum(a.code=="http_401" for a in s.scalars(select(SecurityEvent))),capacity=dict(cpu=8,ram_mib=d["host"]["memory_mib"],disk_gib=int(d["host"]["free_gib"]),resources=1),health="Local development · runtime restricted",metrics=[],activity=[]))
    @app.get(PREFIX+"/admin/resources")
    async def admin_resources(request:Request,identity=Depends(permission("resource.manage_all"))):
        d=await runtime(operator,"/status")
        return out(request,views(d))
    @app.get(PREFIX+"/admin/audit")
    def audit(request:Request,identity=Depends(permission("security.read")),s=Depends(db, scope="function")):
        return out(request,[dict(event_id=a.id,actor=a.actor_id,action=a.action,target=a.target_id,reason=a.reason,result=a.result,occurred_at=iso(a.timestamp)) for a in s.scalars(select(AuditLog).order_by(AuditLog.timestamp.desc()).limit(100))])
    @app.get(PREFIX+"/admin/security")
    def security(request:Request,identity=Depends(permission("security.read")),s=Depends(db, scope="function")):
        return out(request,[dict(event_id=a.id,actor=a.actor_id or "",action=a.code,result="blocked",occurred_at=iso(a.timestamp)) for a in s.scalars(select(SecurityEvent).order_by(SecurityEvent.timestamp.desc()).limit(100))])
