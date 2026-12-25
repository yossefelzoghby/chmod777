"""Private laptop Podman adapter using Task 4 managers; never uses a daemon.

Only the immutable local operator may use it. The storage is not the user's
existing Podman store. Image admission is based on a fresh scan of a local
image archive; unscanned, stale, and changed images cannot be launched.
"""
import asyncio, json, os, re, shutil, subprocess, tempfile, time, uuid, pwd
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from docker_management.podman_runtime import PodmanAdapter, AdapterConfig, RuntimeIdentity
from docker_management.container_manager import ContainerManager, ContainerRecord
from docker_management.image_manager import ImageManager
from docker_management.registry_manager import RegistryManager
from docker_management.workspace_manager import WorkspaceManager
from docker_management.security_policy import HostSecurityContext, SecurityPolicy
from docker_management.runtime_interface import Allocation, ContainerSpec, ImageReference, PodmanError
from docker_management.image_scanner import ScanPolicy, TrivyScanner
from billing.pricing import make_v1_policy, ResourceAllocation
from integration.local_cloud import CloudError, free_gib, memory_available_mib

POLICY=make_v1_policy()
def iso(t=None): return datetime.fromtimestamp(time.time() if t is None else t, timezone.utc).isoformat()
def canonical(text):
    if not isinstance(text,str): raise CloudError("Image reference required.")
    ref=ImageReference.parse(text)
    if ref.registry!="docker.io" or not ref.tag or ref.digest: raise CloudError("Use an explicit Docker Hub image tag.")
    return str(ref)
def check_build(text):
    if not isinstance(text,str) or not text.strip() or len(text.encode())>65536:
        raise CloudError("Containerfile is empty or too large.")
    # No external build frontend, arbitrary context, mounts, or URL ADD.
    if re.search(r"(?im)^\s*#\s*(syntax|escape)\s*=|^\s*(ADD|ONBUILD)\b|--mount\b|--security\b|--network\b|--device\b",text):
        raise CloudError("Unsupported build instruction (mounts, external frontends, ADD and ONBUILD are disabled).")
    for match in re.finditer(r"(?im)^\s*FROM\s+(\S+)",text):
        if match[1]!="scratch": canonical(match[1])

class LaptopPolicy(SecurityPolicy):
    """Use the verified host default seccomp profile, not a literal filename "default"."""
    def __init__(self,context,profile):
        super().__init__(context);self.profile=profile
    def evaluate(self,*a,**kw):
        d=super().evaluate(*a,**kw)
        if d.allowed:
            d.flags=[("seccomp="+self.profile if x=="seccomp=default" else x) for x in d.flags]
            d.flags+=["--pull","never","--image-volume","ignore"]
        return d

class LocalPodman:
    def __init__(self,owner,root,storage):
        self.owner=owner;self.root=Path(root);self.storage=storage
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.lock=asyncio.Lock()
        self.ready=False; self.status="Checking rootless Podman";self.manager=None
        self.saved=storage.get_cursor("podman:"+owner) or {}
        self.scans=self.saved.get("scans",{});self.history=self.saved.get("history",{})
        self.meter={str(k):dict(v) for k,v in self.saved.get("meter",{}).items()}
        self.last={}; self.image_cache=[];self.container_cache=[]
        self.registry=RegistryManager()
    def init(self):
        home=self.root/"home";run=self.root/"runtime"
        for p in (home,run,run/"tmp",home/".local/share",home/".config"): p.mkdir(mode=0o700,parents=True,exist_ok=True)
        binary=shutil.which("podman")
        if not binary: raise CloudError("Podman is not installed.")
        identity=RuntimeIdentity(self.owner,pwd.getpwuid(os.getuid()).pw_name,os.getuid(),os.getgid(),str(home),str(home/".local/share/containers/storage"),str(run),str(self.root/"workspace"))
        self.adapter=PodmanAdapter(identity,AdapterConfig(binary=binary, build_with_cgroupfs=True))
        facts=self.adapter.ensure_rootless()
        info=self.adapter.run(["info","--format","json"])
        if not info.ok: raise CloudError("Podman host inspection failed.")
        host=json.loads(info.stdout)["host"];security=host.get("security",{})
        if security.get("seccompEnabled") is not True or not facts.rootless or facts.cgroup_version!="v2":
            raise CloudError("Rootless cgroup v2 and seccomp must be available.")
        # WSL may lack LSM support; this remains a trusted local-operator profile.
        aa=Path("/sys/module/apparmor/parameters/enabled")
        apparmor=(
            aa.exists()
            and aa.read_text().strip()=="Y"
            and security.get("apparmorEnabled") is True
        )
        se=Path("/sys/fs/selinux/enforce")
        selinux=se.exists() and se.read_text().strip()=="1"
        profile=security.get("seccompProfilePath") or "/usr/share/containers/seccomp.json"
        if not isinstance(profile,str) or not profile.startswith("/") or not Path(profile).is_file():raise CloudError("Default seccomp profile unavailable.")
        context=HostSecurityContext(True,"v2",True,apparmor,selinux)
        self.workspace=WorkspaceManager(self.root/"workspace")
        self.images=ImageManager(self.adapter,self.owner,self.owner,self.registry,self.workspace)
        self.manager=ContainerManager(self.adapter,LaptopPolicy(context,profile),self.owner,self.owner,allow_restart_policies=("no",))
        for r in self.saved.get("records",[]):
            if r.get("owner_id")!=self.owner or r.get("state")=="deleted": continue
            a=r["allocation"]
            rec=ContainerRecord(r["container_id"],self.owner,self.owner,r["name"],r["image"],r["state"],Allocation(Decimal(a["cpu"]),int(a["ram_mib"]),int(a["disk_gib"])),"no",datetime.fromisoformat(r["created_at"]),r.get("engine_id"),"none")
            self.manager._records[rec.platform_id]=rec
        self.refresh()
        # Do not adopt workloads absent from the private persisted inventory.
        known={r.engine_id for r in self.manager._records.values() if r.state!="deleted"}
        ps=self.adapter.ps()
        if not ps.ok: raise CloudError("Unable to inspect private container inventory.")
        for row in json.loads(ps.stdout or "[]"):
            if str(row.get("Id") or row.get("ID")) not in known:
                raise CloudError("Unknown container in the private store; reconcile locally.")
        self.ready=True;self.status="Rootless Podman ready"
        if not shutil.which("trivy"): self.status+="; Trivy missing (image launch blocked)"
    def require(self):
        if not self.ready: raise CloudError(self.status)
    def persist(self):
        self.storage.set_cursor("podman:"+self.owner,{"scans":self.scans,"history":self.history,"meter":self.meter,"records":[r.as_dict() for r in self.manager._records.values()] if self.manager else self.saved.get("records",[])})
    def refresh(self):
        if not self.manager:return
        now=time.monotonic()
        for row in self.manager.list_containers():
            rid=row["container_id"];a=row["allocation"];state=row["state"]
            old=self.meter.setdefault(rid,{"cost":"0","seconds":0.0,"state":state})
            dt=max(0,now-self.last.get(rid,now)); self.last[rid]=now
            prev=old["state"]
            if prev=="running":old["seconds"]+=dt
            if prev in ("running","paused","stopped"):
                rate=POLICY.hourly_rate_ct("container",ResourceAllocation(Decimal(a["cpu"]),int(a["ram_mib"]),int(a["disk_gib"])),prev)
                old["cost"]=str(Decimal(old["cost"])+rate*Decimal(str(dt))/Decimal(3600))
            old["state"]=state
            rate=POLICY.hourly_rate_ct("container",ResourceAllocation(Decimal(a["cpu"]),int(a["ram_mib"]),int(a["disk_gib"])),state) if state in ("running","paused","stopped") else Decimal(0)
            self.history[rid]=dict(id=rid,kind="container",name=row["name"],image=row["image"],state=state,cpu=float(a["cpu"]),ram_mib=int(a["ram_mib"]),disk_gib=int(a["disk_gib"]),created_at=datetime.fromisoformat(row["created_at"]).timestamp(),runtime_seconds=int(old["seconds"]),cost_ct=float(old["cost"]),rate_ct_hour=float(rate),network="isolated-offline")
        self.container_cache=[r for r in self.history.values() if r["state"] not in ("deleted",)]
        self.image_cache=self.list_images()
        self.persist()
    def total(self): return sum((Decimal(v["cost"]) for v in self.meter.values()),Decimal(0))
    def list_images(self):
        result=self.adapter.run(["image","ls","--format","json"])
        if not result.ok: raise CloudError("Could not list private images.")
        rows=[]
        for item in json.loads(result.stdout or "[]"):
            names=item.get("Names") or []
            if isinstance(names,str):names=[names]
            if not names and item.get("Repository") and item.get("Tag"):names=[item["Repository"]+":"+item["Tag"]]
            for name in names:
                try: ref=canonical(name)
                except (CloudError,PodmanError):continue
                iid=str(item.get("Id") or item.get("ID") or "")
                scan=self.scans.get(ref,{})
                fresh=scan.get("id")==iid and time.time()-scan.get("time",0)<86400
                repo,tag=ref.rsplit(":",1)
                rows.append(dict(image_id=ref,name=repo,tag=tag,digest=str(item.get("Digest") or iid),size_mib=round(int(item.get("Size") or 0)/1048576,1),created_at=iso(float(item["Created"])) if isinstance(item.get("Created"),(int,float)) else str(item.get("CreatedAt") or iso()),scan=scan.get("status","pending") if fresh else "pending",critical=scan.get("critical",0) if fresh else 0,high=scan.get("high",0) if fresh else 0,scan_at=iso(scan["time"]) if fresh else None))
        return rows
    def image_id(self,ref):
        iid=self.images.inspect_image(ref)["image_id"]
        if not iid:raise CloudError("Image identity unavailable.")
        return iid
    def scan(self,ref):
        # Scan local bytes, never resolve a mutable registry tag in the scanner.
        iid=self.image_id(ref)
        record=dict(id=iid,time=time.time(),status="denied",critical=0,high=0)
        self.scans[ref]=record
        self.persist()
        trivy=shutil.which("trivy")
        if not trivy: return
        if free_gib()<12: raise CloudError("Insufficient space for image scan.")
        cache=self.root/"trivy";cache.mkdir(mode=0o700,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as d:
            archive=Path(d)/"image.tar"
            saved=self.adapter.run(["image","save","--format","docker-archive","--output",str(archive),ref],timeout=180)
            if not saved.ok:raise CloudError("Cannot export local image for scanning.")
            env={"PATH":"/usr/local/bin:/usr/bin:/bin","HOME":str(cache),"LANG":"C.UTF-8"}
            def runner(argv):
                # Task 4 scanner supplies the image flags; replace the last reference
                # with the exact local archive and ask Trivy to use our private cache.
                return subprocess.run([trivy,"--cache-dir",str(cache),*argv[:-1],"--input",str(archive)],env=env,capture_output=True,timeout=300,check=False)
            report=TrivyScanner(runner=runner,timeout=300).scan(ref,iid)
            # Task 4's metadata parser reads image creation time; use the scanner DB's update time instead.
            try:
                meta=json.loads((cache/"db"/"metadata.json").read_text())
                db_time=datetime.fromisoformat(meta["UpdatedAt"].replace("Z","+00:00"))
                report.db_updated_at=db_time
                fresh=0<=(datetime.now(timezone.utc)-db_time).total_seconds()<72*3600
            except (OSError,ValueError,KeyError,TypeError): fresh=False
            decision=ScanPolicy().evaluate(report)
            record.update(status="passed" if report.available and fresh and decision.allowed and self.image_id(ref)==iid else "denied",critical=report.severities.get("CRITICAL",0),high=report.severities.get("HIGH",0))
        self.persist()
    def pull(self,ref):
        self.require();ref=canonical(ref)
        if free_gib()<12:raise CloudError("Insufficient free disk.")
        job=self.images.pull_image(ref)
        if job.state!="succeeded":raise CloudError("Image pull failed.")
        self.scan(ref);self.refresh()
    def build(self,ref,content):
        self.require();ref=canonical(ref);check_build(content)
        if free_gib()<12:raise CloudError("Insufficient free disk.")
        rel="build-"+uuid.uuid4().hex
        self.workspace.write_file(self.owner,rel+"/Dockerfile",content)
        try:
            job=self.images.build_image(rel+"/Dockerfile",ref,rel)
            if job.state!="succeeded":
                detail = str(job.error or "Unknown Podman error")
                print("Podman build failed:", detail, flush=True)
                raise CloudError("Build failed: " + detail[:160])
            self.scan(ref)
        finally:
            shutil.rmtree(self.workspace.resolve(self.owner,rel),ignore_errors=True)
        self.refresh()
    def remove(self,ref):
        self.require();ref=canonical(ref);self.images.remove_image(ref);self.scans.pop(ref,None);self.refresh()
    def create(self,b):
        self.require()
        ref=canonical(b["image"])
        scan=self.scans.get(ref,{})
        if scan.get("status")!="passed" or time.time()-scan.get("time",0)>86400 or scan.get("id")!=self.image_id(ref):
            raise CloudError("A fresh passed scan of this exact image is required. Pull or build it again.")
        if b.get("ports") or b.get("volume") or b.get("restart_policy","no")!="no":
            raise CloudError("Local mode does not publish ports, mount volumes or autorun containers.")
        if b.get("network")!="isolated-offline":raise CloudError("Select the isolated network.")
        if free_gib()<12 or memory_available_mib()<int(b["ram_mib"])+1024:raise CloudError("Insufficient host capacity.")
        env={}
        if len(b.get("environment",[]))>32 or len(b.get("command",[]))>32:raise CloudError("Configuration too large.")
        for v in b.get("environment",[]):
            if v.get("secret"):raise CloudError("Secret injection is unavailable in the local runtime.")
            if not isinstance(v.get("value"),str) or len(v["value"])>2048:raise CloudError("Invalid environment variable.")
            env[v["name"]]=v["value"]
        command = tuple(b.get("command", []))

        # Default foreground process for interactive base images.
        if not command:
            repository = ref.rsplit(":", 1)[0]
            if repository in {
                "docker.io/library/alpine",
                "docker.io/library/ubuntu",
                "docker.io/library/debian",
                "docker.io/library/busybox",
            }:
                command = ("sleep", "3600")

        spec=ContainerSpec(self.owner,self.owner,ImageReference.parse(ref),b["name"],Allocation(Decimal(str(b["cpu"])),int(b["ram_mib"]),int(b["disk_gib"])),command=command,env=env,restart_policy="no",network="none")
        rec=self.manager.create_container(spec,request_id=uuid.uuid4().hex)
        # Persist before starting so an interrupted launcher can reconcile its own record.
        self.persist()
        try:
            # Inspect real runtime configuration, not merely requested limits.
            result=self.adapter.run(["inspect","--type","container",rec.engine_id])
            if not result.ok:raise CloudError("Container security configuration unavailable.")
            row=json.loads(result.stdout)[0];hc=row.get("HostConfig",{})
            memory=int(hc.get("Memory") or 0)
            nano=int(hc.get("NanoCpus") or 0)
            quota=int(hc.get("CpuQuota") or 0);period=int(hc.get("CpuPeriod") or 0)
            cpu=float(spec.allocation.cpu)
            cpu_limit=nano/1e9 if nano else quota/period if period and quota>0 else 0
            if memory<=0 or memory>spec.allocation.ram_mib*1048576 or not 0<cpu_limit<=cpu+0.001 or hc.get("Privileged") or not hc.get("ReadonlyRootfs"):
                raise CloudError("Runtime could not confirm required CPU, memory and root filesystem isolation.")
            self.manager.start(rec.platform_id)
        except Exception:
            self.manager.delete(rec.platform_id,force=True);self.refresh();raise
        self.refresh();return rec.platform_id
    def action(self,rid,action):
        self.require();rec=self.manager._record(rid);self.refresh()
        if action in ("start","restart","resume"):
            scan=self.scans.get(rec.image,{})
            if scan.get("status")!="passed" or time.time()-scan.get("time",0)>86400 or scan.get("id")!=self.image_id(rec.image):
                raise CloudError("Refresh the image scan before starting.")
        if action not in ("start","stop","restart","pause","resume","delete"):raise CloudError("Unsupported container operation.")
        getattr(self.manager,action)(rid)
        self.refresh()
    def logs(self,rid):
        self.require();return self.manager.logs(rid,tail=200)["lines"]
    def stop_all(self):
        if not self.manager:return
        for r in list(self.manager._records.values()):
            if r.state in ("running","paused"):
                try:
                    if r.state=="paused":self.manager.resume(r.platform_id)
                    self.manager.stop(r.platform_id)
                except PodmanError: self.manager.delete(r.platform_id,force=True)
        self.refresh()
