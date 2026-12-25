"""Private, single-operator, networkless KVM worker. No public HTTP listener."""
import asyncio, os, tempfile, signal, time, re, pty, errno, struct, fcntl, termios, contextlib, uuid, shutil
from integration.local_cloud import VM
from decimal import Decimal
from billing.storage_interface import SQLiteStorage
from pathlib import Path
from aiohttp import web, WSMsgType
from integration.local_cloud import Cloud, CloudError, MASTER_ROOT, public_catalog, free_gib
from integration.local_podman import LocalPodman
from integration.registry_search import registry_results
from docker_management.runtime_interface import PodmanError
from networking.ssh_gateway import SSHTransport
from integration.ssh_local import pinned_guest_key,qemu_owns_listener,ssh_handshake_timeout

async def main():
    if os.geteuid()==0: raise RuntimeError("Runtime must be unprivileged")
    socket=Path(os.environ["CHMOD_RUNTIME_SOCKET"])
    durable=Path(os.environ["CHMOD_STATE_DIR"])/"vms"
    durable.mkdir(mode=0o700,parents=True,exist_ok=True)
    # Ensure the worker's single instance even if the previous launcher crashed.
    lockfd=os.open(durable/"worker.lock",os.O_CREAT|os.O_RDWR,0o600)
    try:fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:raise RuntimeError("Another VM worker is running.")
    with contextlib.nullcontext(str(durable)) as directory:
        cloud=Cloud(MASTER_ROOT,Path(directory))
        cloud.persistent=True
        owner=os.environ["CHMOD_LOCAL_OPERATOR_ID"]
        storage=SQLiteStorage(str(Path(os.environ["CHMOD_STATE_DIR"])/"local-meter.sqlite3"))
        saved=storage.get_cursor("local-meter:"+owner) or {}
        cloud.retired=Decimal(saved.get("total","0"))
        history=saved.get("history",{})
        created={}
        retained_vms=saved.get("vms",[saved["vm"]] if saved.get("vm") else [])
        for retained in retained_vms:
            folder=retained["folder"]
            if not re.fullmatch(r"[a-f0-9]{32}",folder):raise RuntimeError("Invalid private VM inventory")
            path=durable/folder
            if path.is_symlink() or not (path/"instance.qcow2").is_file():raise RuntimeError("Retained VM disk missing")
            pid=retained.get("pid")
            if pid:
                try:
                    cmd=Path("/proc")/str(int(pid))/"cmdline"
                    if cmd.is_file() and str(path/"instance.qcow2").encode() in cmd.read_bytes():raise RuntimeError("Previous QEMU process is still active. Stop it before restarting the portal.")
                except FileNotFoundError:pass
            profile=cloud.catalog.get(retained["os_id"])
            if not profile:raise RuntimeError("Retained OS no longer registered")
            profile={**profile,"minimum":{**profile["minimum"],"vcpu":retained["cpu"],"ram_mib":retained["ram_mib"]}}
            v=VM(path,profile,retained["name"],retained["disk_gib"])
            v.id=str(uuid.UUID(retained["id"]));v.cost=Decimal(retained["cost"]);v.runtime=retained["runtime"]
            v.ssh_enabled=bool(retained.get("ssh"));v.ssh_username=retained.get("username")
            seed_path=path/"seed.iso"
            if seed_path.is_symlink():raise RuntimeError("Invalid retained seed")
            v.seed=seed_path if seed_path.is_file() else None
            if v.ssh_enabled and (v.seed is None or not (path/"guest-key").is_file()):raise RuntimeError("Retained guest credentials missing")
            cloud.vms[v.id]=v;created[v.id]=retained["created_at"];cloud.retired-=v.cost
        expected={r["folder"] for r in retained_vms}
        leftovers={p.name for p in durable.iterdir() if p.is_dir()}-expected
        if leftovers:raise RuntimeError("Unreconciled VM disk from an interrupted operation; no disk will be overwritten.")
        pod=LocalPodman(owner,Path(os.environ["CHMOD_STATE_DIR"])/"podman"/owner,storage)
        async def pod_setup():
            try: await asyncio.to_thread(pod.init)
            except Exception as e:
                pod.status="Podman unavailable: "+(str(e)[:220] if isinstance(e,(CloudError,PodmanError)) else type(e).__name__)
            cloud.podman_status=pod.status
        async def pod_meter():
            while True:
                await asyncio.sleep(3)
                if not pod.ready:continue
                async with pod.lock:
                    try:
                        if free_gib()<15:await asyncio.to_thread(pod.stop_all)
                        else:await asyncio.to_thread(pod.refresh)
                    except Exception:
                        pod.status="Private Podman inventory unavailable"
                        pod.ready=False
                        try: await asyncio.to_thread(pod.stop_all)
                        except Exception: pass
        def checkpoint():
            saved_vms=[]
            for v in cloud.vms.values():
                row=v.view()
                history[v.id]={**row,"created_at":created[v.id]}
                saved_vms.append(dict(folder=v.path.name,id=v.id,os_id=v.profile["id"],name=v.name,cpu=v.cpu,ram_mib=v.ram,disk_gib=v.disk,created_at=created[v.id],cost=str(v.cost),runtime=v.runtime,ssh=v.ssh_enabled,username=v.ssh_username,pid=(v.qemu_pid or v.proc.pid) if v.proc else None))
            total=cloud.retired+sum((v.cost for v in cloud.vms.values()),Decimal(0))
            with storage.transaction():
                storage.set_cursor("local-meter:"+owner,{"total":str(total),"history":history,"vms":saved_vms})
        async def meter():
            while True:
                await asyncio.sleep(2)
                async with cloud.lock: checkpoint()

        @web.middleware
        async def errors(req,handler):
            try: return await handler(req)
            except PodmanError as e: return web.json_response({"error":str(e)[:240]},status=409)
            except CloudError as e: return web.json_response({"error":str(e)},status=409)
            except (OSError,ValueError,TypeError,KeyError,ArithmeticError) as e:
                print(type(e).__name__,flush=True)
                return web.json_response({"error":"Runtime operation failed"},status=503)
        app=web.Application(middlewares=[errors],client_max_size=131072)
        def owned(req):
            if owner!=req.headers.get("X-Owner") or req.match_info.get("id") not in cloud.vms: raise web.HTTPNotFound()
        samples={}
        ticks=os.sysconf("SC_CLK_TCK")
        def vm_metric(v):
            if not v or v.state not in ("running","paused") or not v.proc:return None
            try:
                pid=v.qemu_pid or v.proc.pid
                stat=(Path("/proc")/str(pid)/"stat").read_text().rsplit(")",1)[1].split()
                elapsed=float(stat[11])+float(stat[12]);now=time.monotonic()
                old=samples.get(pid);samples[pid]=(elapsed,now)
                cpu=min(100,max(0,(elapsed-old[0])/ticks/(now-old[1])/v.cpu*100)) if old and now>old[1] else None
                rss=int((Path("/proc")/str(pid)/"statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")
                disk=(v.path/"instance.qcow2").stat().st_blocks*512
                from datetime import datetime,timezone
                return dict(time=datetime.now(timezone.utc).isoformat(),cpu=cpu,ram=min(100,rss/(v.ram*1048576)*100),storage=min(100,disk/(v.disk*1073741824)*100),network=None,spend=float(v.cost))
            except (OSError,ValueError,IndexError):return None
        async def status(req):
            visible=owner==req.headers.get("X-Owner")
            async with cloud.lock:
                return status_snapshot(req)
        def status_snapshot(req):
            visible=owner==req.headers.get("X-Owner")
            rows=[{**v.view(),"created_at":created.get(v.id,time.time())} for v in cloud.vms.values()] if visible else []
            return web.json_response({"vms":rows,"catalog":public_catalog(cloud.catalog),
                "host":{**cloud.view()["host"],"podman":pod.status,"podman_ready":pod.ready},"spent":float(cloud.retired+sum((v.cost for v in cloud.vms.values()),Decimal(0))+pod.total()) if visible else 0,
                "busy":bool(cloud.vms) and not visible,"history":list(history.values())+list(pod.history.values()) if visible else [],"containers":pod.container_cache if visible else [],"images":pod.image_cache if visible else [],"vm_metrics":{v.id:vm_metric(v) for v in cloud.vms.values()} if visible else {}})
        async def create(req):
            operator_only(req)
            b=await req.json()
            v=await cloud.create(b["os_id"],b["name"],b["cpu"],b["ram_mib"],b["disk_gib"],b.get("identity"))
            created[v.id]=time.time()
            checkpoint()
            return web.json_response({"resource_id":v.id})
        async def action(req):
            nonlocal owner
            owned(req)
            async with cloud.lock: checkpoint()
            await cloud.action(req.match_info["id"],req.match_info["action"])
            async with cloud.lock: checkpoint()
            # Keep lifetime billing attached to the original operator until worker shutdown.
            return await status(req)
        async def vnc(req):
            owned(req)
            async with cloud.lock:
                v=cloud.require(req.match_info["id"])
                if v.state!="running" or v.connected: raise web.HTTPConflict()
                reader,writer=await asyncio.open_unix_connection(str(v.socket))
                v.connected=True
                generation=v.generation
            ws=web.WebSocketResponse(protocols=("binary",),compress=False,max_msg_size=1024*1024)
            tasks=[]
            try:
                await ws.prepare(req)
                async def out():
                    while data:=await reader.read(65536): await ws.send_bytes(data)
                async def inc():
                    async for msg in ws:
                        if msg.type!=WSMsgType.BINARY: break
                        writer.write(msg.data); await writer.drain()
                async def guard():
                    while generation==v.generation and v.state=="running": await asyncio.sleep(.5)
                tasks=[asyncio.create_task(f()) for f in (out,inc,guard)]
                await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks: t.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
                writer.close()
                v.connected=False
                await ws.close()
            return ws
        def operator_only(req):
            if owner!=req.headers.get("X-Owner"):raise web.HTTPNotFound()
        async def pod_request(req):
            operator_only(req)
            b=await req.json()
            op=req.match_info["op"]
            if op=="registry":
                return web.json_response({"results":await registry_results(pod.registry,b.get("q",""))})
            async with pod.lock:
                if op=="stop-all":
                    await asyncio.to_thread(pod.stop_all)
                    return web.json_response({"ok":True})
                pod.require()
                if op=="pull":await asyncio.to_thread(pod.pull,b["reference"])
                elif op=="build":await asyncio.to_thread(pod.build,b["reference"],b["content"])
                elif op=="remove":await asyncio.to_thread(pod.remove,b["reference"])
                elif op=="create":
                    rid=await asyncio.to_thread(pod.create,b)
                    return web.json_response({"resource_id":rid})
                elif op=="action":await asyncio.to_thread(pod.action,b["id"],b["action"])
                elif op=="logs":return web.json_response({"lines":await asyncio.to_thread(pod.logs,b["id"])})
                else:raise web.HTTPNotFound()
                return web.json_response({"ok":True})
        async def ssh(req):
            owned(req)
            import asyncssh
            async with cloud.lock:
                v=cloud.require(req.match_info["id"])
                if v.state!="running" or not v.ssh_enabled or not v.ssh_port:raise web.HTTPConflict()
                generation=v.generation; port=v.ssh_port
                username=v.ssh_username
                private=asyncssh.read_private_key(str(v.path/"guest-key"))
                timeout=ssh_handshake_timeout(v)
            # A slow guest must not hold the VM lifecycle lock during SSH negotiation.
            key=await pinned_guest_key(v)
            if v.generation!=generation or v.state!="running" or v.ssh_port!=port or not v.proc or not qemu_owns_listener(v.qemu_pid or v.proc.pid,port,host=v.ssh_host):
                raise CloudError("Guest changed during SSH authorization.")
            try:
                conn=await asyncssh.connect(v.ssh_host,port=port,username=username,known_hosts=([key],[],[]),client_keys=[private],agent_path=None,config=None,preferred_auth=["publickey"],connect_timeout=timeout,login_timeout=timeout)
                if v.generation!=generation or v.state!="running" or not v.proc or not qemu_owns_listener(v.qemu_pid or v.proc.pid,port,host=v.ssh_host):
                    conn.close();await conn.wait_closed();raise CloudError("Guest changed during SSH connection.")
                process=await conn.create_process(term_type="xterm-256color",term_size=(80,24),encoding=None,stderr=asyncssh.STDOUT)
            except (asyncssh.Error,OSError):
                if "conn" in locals():conn.close();await conn.wait_closed()
                raise CloudError("Guest SSH unavailable or host key rejected. Finish guest setup in VNC.")
            transport=SSHTransport(conn,process)
            ws=web.WebSocketResponse(protocols=("binary",),max_msg_size=1024*1024,compress=False)
            tasks=[]
            try:
                await ws.prepare(req)
                async def outbound():
                    while data:=await transport.read(): await ws.send_bytes(data)
                async def inbound():
                    async for msg in ws:
                        if msg.type==WSMsgType.BINARY:await transport.write(msg.data)
                        elif msg.type==WSMsgType.TEXT:
                            try:
                                b=__import__("json").loads(msg.data)
                                if b.get("type")=="resize":await transport.resize(max(1,min(500,int(b["cols"]))),max(1,min(500,int(b["rows"]))))
                            except (ValueError,KeyError,TypeError):break
                        else:break
                async def guard():
                    while generation==v.generation and v.state=="running":await asyncio.sleep(.5)
                tasks=[asyncio.create_task(f()) for f in (outbound,inbound,guard)]
                await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks:t.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
                await transport.close();await ws.close()
            return ws
        async def terminal(req):
            operator_only(req);pod.require()
            async with pod.lock:
                rec=pod.manager._record(req.match_info["id"])
                if pod.manager.get_status(rec.platform_id)["state"]!="running" or not re.fullmatch(r"[a-f0-9]{64}",rec.engine_id or ""):
                    raise web.HTTPConflict()
                # Only the recorded container's engine ID can be executed, never the host.
                argv=pod.adapter.validate_argv([pod.adapter.config.binary,"exec","-it",rec.engine_id,"/bin/sh"])
                master,slave=pty.openpty()
                try:
                    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",24,80,0,0))
                    terminal_tmp=__import__("tempfile").TemporaryDirectory(prefix="cm-term.",dir="/tmp")
                    terminal_env=pod.adapter.environment()
                    terminal_env["TMPDIR"]=terminal_tmp.name
                    try:
                        child=await asyncio.create_subprocess_exec(*argv,stdin=slave,stdout=slave,stderr=slave,env=terminal_env,cwd=pod.adapter.identity.home,start_new_session=True)
                    except BaseException:
                        terminal_tmp.cleanup()
                        raise
                except BaseException:
                    os.close(master);raise
                finally:os.close(slave)
            ws=web.WebSocketResponse(protocols=("binary",),max_msg_size=1024*1024,compress=False)
            loop=asyncio.get_running_loop();queue=asyncio.Queue(maxsize=64)
            def read():
                try:d=os.read(master,65536)
                except OSError:d=b""
                if queue.full():loop.remove_reader(master);child.terminate();return
                queue.put_nowait(d)
                if not d:loop.remove_reader(master)
            tasks=[]
            try:
                await ws.prepare(req)
                loop.add_reader(master,read)
                async def out_term():
                    while data:=await queue.get():await ws.send_bytes(data)
                async def in_term():
                    async for msg in ws:
                        if msg.type==WSMsgType.BINARY:await asyncio.to_thread(os.write,master,msg.data)
                        elif msg.type==WSMsgType.TEXT:
                            try:
                                b=__import__("json").loads(msg.data)
                                if b.get("type")=="resize":fcntl.ioctl(master,termios.TIOCSWINSZ,struct.pack("HHHH",max(1,min(500,int(b["rows"]))),max(1,min(500,int(b["cols"]))),0,0))
                            except (ValueError,KeyError,TypeError):break
                        else:break
                async def guard():
                    while child.returncode is None and rec.state=="running" and pod.ready:await asyncio.sleep(.5)
                tasks=[asyncio.create_task(f()) for f in (out_term,in_term,guard)]
                await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            finally:
                loop.remove_reader(master)
                for t in tasks:t.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
                os.close(master)
                if child.returncode is None:
                    child.terminate()
                    try:await asyncio.wait_for(child.wait(),3)
                    except asyncio.TimeoutError:child.kill();await child.wait()
                terminal_tmp.cleanup()
                await ws.close()
            return ws
        app.router.add_get("/status",status)
        app.router.add_post("/create",create)
        app.router.add_post("/vm/{id}/{action:start|stop|delete|shutdown|pause|resume|restart}",action)
        app.router.add_get("/vnc/{id}",vnc)
        app.router.add_get("/ssh/{id}",ssh)
        app.router.add_get("/terminal/{id}",terminal)
        app.router.add_post("/podman/{op}",pod_request)
        runner=web.AppRunner(app,access_log=None,shutdown_timeout=3)
        await runner.setup()
        await web.UnixSite(runner,str(socket)).start()
        socket.chmod(0o600)
        tasks=[asyncio.create_task(cloud.watch()),asyncio.create_task(pod_setup()),asyncio.create_task(pod_meter()),asyncio.create_task(meter())]
        stop=asyncio.Event()
        for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
            asyncio.get_running_loop().add_signal_handler(sig,stop.set)
        try: await stop.wait()
        finally:
            for t in tasks: t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            for v in list(cloud.vms.values()):await cloud._stop(v)
            try:await asyncio.to_thread(pod.stop_all)
            except Exception:pass
            checkpoint()
            storage.close()
            await runner.cleanup()
            socket.unlink(missing_ok=True)
    os.close(lockfd)
if __name__=="__main__": asyncio.run(main())
