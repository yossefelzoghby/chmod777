"""Local single-operator real VM integration. Not a production multi-tenant API."""
import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
import uuid
from decimal import Decimal
from pathlib import Path

from aiohttp import web, WSMsgType
from billing.pricing import ResourceAllocation, make_v1_policy
from provisioning.catalog_manager import list_templates
from integration.guest_password import password_mode
from integration.freebsd_password_master import derived_master
from integration.offline_guest_password import OfflineGuestError,update_linux_firstboot,inject_windows_password

PORT = 5175
HOST = f"127.0.0.1:{PORT}"
ORIGIN = "http://" + HOST
COOKIE = "chmod777_local"
MASTER_ROOT = Path(os.environ.get("CHMOD_IMAGE_ROOT",str(Path.home() / "chmod777_storage" / "templates")))
PROJECT = Path(__file__).resolve().parent.parent
EXCLUDED = {"windows-10", "windows-server-2022-desktop", "windows-server-2022-core"}
GIB = 1024**3
POLICY = make_v1_policy()
PAIRS = (
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
)

class CloudError(Exception):
    pass

def free_gib():
    paths = [Path.home(), Path("/mnt/e"), Path("/tmp")]
    return min(shutil.disk_usage(p).free for p in paths if p.exists()) / GIB

def memory_available_mib():
    try:
        return int(re.search(r"^MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text(),re.M)[1]) // 1024
    except (OSError, TypeError, ValueError):
        return 0

def firmware_pair():
    for code, variables in PAIRS:
        if Path(code).is_file() and Path(variables).is_file():
            return code, variables
    return None

SECURE_PAIRS=(
    ("/usr/share/OVMF/OVMF_CODE_4M.ms.fd","/usr/share/OVMF/OVMF_VARS_4M.ms.fd"),
    ("/usr/share/OVMF/OVMF_CODE.ms.fd","/usr/share/OVMF/OVMF_VARS.ms.fd"),
)
def windows_firmware():
    for code,variables in SECURE_PAIRS:
        if Path(code).is_file() and Path(variables).is_file():return code,variables
    return None

def arch_desktop_master(root, base_sha):
    root = Path(root)
    image = root / "arch-linux-xfce.qcow2"
    manifest = root / "arch-linux-xfce.json"

    try:
        if any(p.is_symlink() or not p.is_file()
               or p.stat().st_mode & 0o222
               for p in (image, manifest)):
            return None

        record = json.loads(manifest.read_text())
        sha = record["sha256"]

        if (
            record.get("os_id") != "arch-linux"
            or record.get("source_sha256") != base_sha
            or record.get("desktop") != "xfce"
            or record.get("firmware") != "uefi"
            or record.get("root_password_locked") is not True
            or not isinstance(sha, str)
            or not re.fullmatch(r"[a-f0-9]{64}", sha)
        ):
            return None

        return image.name, sha

    except (OSError, ValueError, KeyError, TypeError):
        return None


def current_catalog(root=MASTER_ROOT):
    rows = {}
    for template in list_templates():
        oid = template["os_id"]
        if oid in EXCLUDED:
            continue
        filename = template.get("template_reference")
        if not filename or Path(filename).name != filename:
            continue
        base_sha=template.get("template_sha256")
        upgraded=derived_master(root,base_sha) if oid=="freebsd" else None
        if oid=="arch-linux":
            upgraded=arch_desktop_master(root,base_sha)
        if upgraded:
            filename,sha=upgraded
        else:
            sha=base_sha
        path = root / filename
        reason = ""
        firmware = template.get("locally_tested_firmware") or template.get("firmware")
        if not path.is_file() or path.is_symlink():
            reason = "Master image missing"
        elif oid == "windows-11" and (not windows_firmware() or not shutil.which("swtpm")):
            reason = "Microsoft-enrolled OVMF firmware and swtpm required"
        elif firmware == "uefi" and not firmware_pair():
            reason = "OVMF UEFI firmware unavailable"
        elif firmware not in ("bios","uefi"):
            reason = "Firmware not validated"
        elif not template.get("vnc"):
            reason = "VNC unsupported by template"
        mode=password_mode(oid,freebsd_ready=bool(upgraded))
        if oid=="windows-11" and mode!="automatic" and not reason:
            reason="Run the offline password setup before creating Windows 11."
        rows[oid] = dict(id=oid, name=template["name"],
                         version=template.get("verified_version") or template["version"],
                         firmware=firmware, minimum=template["minimum_resources"],
                         available=not reason, reason=reason, filename=filename, ssh=bool(template.get("ssh")), secure=oid=="windows-11",
                         sha=sha,guest_password_mode=mode)
    return rows

def public_catalog(rows):
    return [{k:v for k,v in row.items() if k not in ("filename","sha")}
            for row in rows.values()]

def run_image(*args):
    result = subprocess.run(["qemu-img",*map(str,args)],capture_output=True,text=True,timeout=180,check=True)
    return result.stdout

def verified_master(path, sha):
    if path.is_symlink() or not path.is_file() or not sha or len(sha)!=64:
        raise CloudError("Master file is not registered.")
    before = path.stat()
    if not stat.S_ISREG(before.st_mode):
        raise CloudError("Master is not a regular disk image.")
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino) or checksum!=sha:
        raise CloudError("Master checksum changed. Restore the verified image before continuing.")
    info=json.loads(run_image("info","--output=json","-f","qcow2",path))
    if (info.get("format")!="qcow2" or info.get("backing-filename") or info.get("encrypted")
        or info.get("format-specific",{}).get("data",{}).get("data-file")):
        raise CloudError("Master must be a standalone QCOW2 image.")
    return math.ceil(info["virtual-size"]/GIB)

class VM:
    def __init__(self, path, profile, name, disk):
        self.id = str(uuid.uuid4())
        self.path = path
        self.profile = profile
        self.name = name
        self.disk = disk
        self.cpu = profile["minimum"]["vcpu"]
        self.ram = profile["minimum"]["ram_mib"]
        self.proc = None
        self.state = "stopped"
        self.runtime = 0.0
        self.cost = Decimal("0")
        self.last = time.monotonic()
        self.error = ""
        self.socket = path / "vnc.sock"
        self.connected = False
        self.generation = 0
        self.ssh_port=None
        self.ssh_host="127.0.0.1"
        self.network_id=None
        self.qemu_pid=None
        self.qmp=path/"qmp.sock"
        self.ssh_enabled=False
        self.ssh_username=None
        self.tpm=None
        self.seed=None
        self.allocation = ResourceAllocation(cpu=self.cpu,ram_mib=self.ram,disk_gib=disk)

    def sample(self):
        now = time.monotonic()
        seconds = max(0,now-self.last)
        if self.state=="running":
            self.runtime += seconds
        rate = POLICY.hourly_rate_ct("vm",self.allocation,self.state)
        self.cost += rate * Decimal(str(seconds)) / Decimal(3600)
        self.last = now
        if self.proc is not None and self.proc.returncode is not None:
            if self.state in ("running","paused"):
                self.state="stopped"
                self.error=f"QEMU stopped (exit code {self.proc.returncode})."
            self.proc = None

    def view(self):
        self.sample()
        return dict(id=self.id,name=self.name,os_id=self.profile["id"],
                    os_name=self.profile["name"],state=self.state,cpu=self.cpu,ram_mib=self.ram,
                    disk_gib=self.disk,runtime_seconds=int(self.runtime),
                    cost_ct=float(self.cost),rate_ct_hour=float(POLICY.hourly_rate_ct("vm",self.allocation,self.state)),
                    connected=self.connected,error=self.error,ssh=self.ssh_enabled)

class Cloud:
    def __init__(self, root, workdir, catalog=None):
        self.root=root
        self.workdir=workdir
        self.catalog=catalog if catalog is not None else current_catalog(root)
        self.lock=asyncio.Lock()
        self.vms={}
        self.retired=Decimal(0)
        self.boot=time.monotonic()
        self.tickets={}
        self.podman_status="Checking"
        self.podman_count=None
        self.persistent=False

    @property
    def vm(self):
        return next(iter(self.vms.values()),None)

    @vm.setter
    def vm(self,value):
        if value is None:self.vms.clear()
        else:self.vms[value.id]=value

    async def podman_probe(self):
        if not shutil.which("podman"):
            self.podman_status="Not installed"
            return
        def probe():
            env={k:v for k,v in os.environ.items() if k not in {"DOCKER_HOST","CONTAINER_HOST","CONTAINER_CONNECTION"}}
            rootless=subprocess.check_output(["podman","--remote=false","info","--format","{{.Host.Security.Rootless}}"],env=env,timeout=12,text=True,stderr=subprocess.DEVNULL).strip()
            if rootless!="true":
                return "Rootless provider unavailable",None
            imgs=subprocess.check_output(["podman","--remote=false","images","-q"],env=env,timeout=12,text=True,stderr=subprocess.DEVNULL)
            return "Rootless available",len(set(imgs.split()))
        try:
            self.podman_status,self.podman_count=await asyncio.to_thread(probe)
        except (OSError,subprocess.SubprocessError):
            self.podman_status="Not ready"

    def view(self):
        virtual = self.vm.view() if self.vm else None
        total=self.retired+sum((v.cost for v in self.vms.values()),Decimal(0))
        return dict(vm=virtual,catalog=public_catalog(self.catalog),
                    host=dict(kvm=os.access("/dev/kvm",os.R_OK|os.W_OK),free_gib=round(free_gib(),1),memory_mib=memory_available_mib(),podman=self.podman_status,podman_image_count=self.podman_count),
                    wallet=dict(credits=round(float(Decimal(1000)-total),4),spent=round(float(total),4),
                                session_seconds=int(time.monotonic()-self.boot)))

    async def create(self, os_id, name, cpu=None, ram=None, disk_gib=None, identity=None):
        if not isinstance(os_id,str) or not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,62}",name):
            raise CloudError("Use a VM name with 1–63 letters, digits, spaces, dots, underscores or hyphens.")
        profile=self.catalog.get(os_id)
        if not profile or not profile["available"]:
            raise CloudError("This OS is not available for the local runtime.")
        async with self.lock:
            if self.vm and not self.persistent:
                raise CloudError("One VM per local session. Delete the stopped VM to create another.")
            if free_gib()<12:
                raise CloudError("At least 12 GiB free space is required.")
            # Reuse the approved master, never install or write into it.
            master=self.root/profile["filename"]
            try:
                disk=await asyncio.to_thread(verified_master,master,profile["sha"])
            except (OSError,subprocess.SubprocessError,ValueError) as exc:
                raise CloudError("Master verification failed. Check the console output.") from exc
            profile={**profile,"minimum":dict(profile["minimum"])}
            base=profile["minimum"]
            cpu=base["vcpu"] if cpu is None else cpu
            ram=base["ram_mib"] if ram is None else ram
            disk_gib=max(disk,base["disk_gib"]) if disk_gib is None else disk_gib
            if any(type(x) is not int for x in (cpu,ram,disk_gib)) or not (base["vcpu"]<=cpu<=8 and base["ram_mib"]<=ram<=16384 and max(disk,base["disk_gib"])<=disk_gib<=200):
                raise CloudError("Allocation below master size or outside laptop limits.")
            profile["minimum"].update(vcpu=cpu,ram_mib=ram,disk_gib=disk_gib)
            p=self.workdir/uuid.uuid4().hex
            p.mkdir(mode=0o700)
            try:
                await asyncio.to_thread(run_image,"create","-f","qcow2","-F","qcow2","-b",master,p/"instance.qcow2")
                if disk_gib>disk:
                    await asyncio.to_thread(run_image,"resize",p/"instance.qcow2",str(disk_gib)+"G")
                if profile["firmware"]=="uefi":
                    pair=windows_firmware() if profile.get("secure") else firmware_pair()
                    if not pair:
                        raise CloudError("UEFI firmware unavailable.")
                    shutil.copyfile(pair[1],p/"vars.fd")
            except Exception:
                shutil.rmtree(p)
                raise
            v=VM(p,profile,name,disk_gib)
            self.vms[v.id]=v
            try:
                if identity and identity.get("windows_password") is not None:
                    if os_id!="windows-11" or identity.get("connection")!="vnc" or profile.get("guest_password_mode")!="automatic":
                        raise CloudError("Windows password provisioning unavailable.")
                    try:
                        await asyncio.to_thread(inject_windows_password,p/"instance.qcow2",v.id,identity["hostname"],identity["username"],identity["windows_password"])
                    except OfflineGuestError as exc:
                        raise CloudError(str(exc)) from None
                    finally:
                        identity.pop("windows_password",None)
                elif identity and (identity.get("connection") in ("ssh","both") or identity.get("desktop_password_hash") is not None):
                    if not profile.get("ssh"):raise CloudError("Guest identity provisioning is not supported for this OS.")
                    if identity.get("desktop_password_hash") is not None:
                        if profile.get("guest_password_mode")!="automatic":
                            raise CloudError("Guest password provisioning is unavailable.")
                        if os_id in {"arch-linux","bedrock-linux"}:
                            try:await asyncio.to_thread(update_linux_firstboot,p/"instance.qcow2",os_id)
                            except OfflineGuestError as exc:raise CloudError(str(exc)) from None
                    await asyncio.to_thread(self._seed,v,identity)
                await self._start(v)
            except BaseException:
                await self._stop(v)
                shutil.rmtree(p,ignore_errors=True)
                self.vms.pop(v.id,None)
                raise
            return v

    def _seed(self,v,identity):
        # Task 2 seeds create a distinct guest key. Never reuse the host login key.
        import asyncssh
        from provisioning.seed_manager import create_provisioning_seed
        from provisioning.cloud_init.generator import validate_hostname,validate_username
        username=validate_username(identity["username"])
        hostname=validate_hostname(identity["hostname"])
        key=asyncssh.generate_private_key("ssh-ed25519")
        keyfile=v.path/"guest-key"
        key.write_private_key(str(keyfile));keyfile.chmod(0o600)
        result=create_provisioning_seed(v.id,v.profile["id"],hostname,username,key.export_public_key().decode().strip(),desktop_password_hash=identity.get("desktop_password_hash"))
        seed=Path(result["seed_path"])
        try: shutil.copyfile(seed,v.path/"seed.iso")
        finally: seed.unlink(missing_ok=True)
        (v.path/"seed.iso").chmod(0o600)
        v.seed=v.path/"seed.iso";v.ssh_username=username;v.ssh_enabled=identity.get("connection") in ("ssh","both")

    def require(self,vid):
        if vid not in self.vms:
            raise CloudError("VM is no longer available.")
        self.vms[vid].sample()
        return self.vms[vid]

    async def _start(self,v=None):
        v=v or self.vm
        if v is None or v.state!="stopped" or v.connected:
            raise CloudError("Wait until the previous VM session has disconnected.")
        if not os.access("/dev/kvm",os.R_OK|os.W_OK):
            raise CloudError("KVM unavailable.")
        if free_gib()<(15 if self.persistent else 12) or memory_available_mib()<v.ram+(3072 if self.persistent else 1024) or (self.persistent and sum(x.cpu for x in self.vms.values() if x is not v and x.state in ("running","paused"))+v.cpu>max(1,(os.cpu_count() or 1)-4)):
            raise CloudError("Not enough free disk space or RAM to start the VM.")
        if self.persistent:
            if not v.profile.get("available"):raise CloudError("Template or firmware no longer available.")
            await asyncio.to_thread(verified_master,self.root/v.profile["filename"],v.profile["sha"])
        args=["qemu-system-x86_64","-no-user-config","-machine",
              "pc,accel=kvm" if v.profile["firmware"]=="bios" else "q35,accel=kvm,smm=on" if v.profile.get("secure") else "q35,accel=kvm",
              "-cpu","host","-smp",str(v.cpu),"-m",str(v.ram),
              "-drive",f"file={v.path/'instance.qcow2'},format=qcow2,if={'ide' if v.profile.get('id') == 'windows-11' else 'virtio'}",
              "-nic","none","-display","none","-vga","std","-vnc",f"unix:{v.socket}",
              "-monitor","none","-qmp",f"unix:{v.qmp},server=on,wait=off","-serial","none","-parallel","none",
              "-sandbox","on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]
        if v.profile["firmware"]=="uefi":
            pair=windows_firmware() if v.profile.get("secure") else firmware_pair()
            if not pair:
                raise CloudError("UEFI firmware unavailable.")
            args+=["-drive",f"if=pflash,format=raw,unit=0,readonly=on,file={pair[0]}",
                   "-drive",f"if=pflash,format=raw,unit=1,file={v.path/'vars.fd'}"]
        if v.seed:
            args+=["-drive",f"file={v.seed},format=raw,media=cdrom,readonly=on"]
        # The privileged helper creates only networking; QEMU runs as this user.
        network_id=v.id.replace("-", "")[:8]
        helper="/usr/local/sbin/chmod777-guest-network"
        if not os.path.isfile(helper):raise CloudError("Guest network helper is not installed.")
        v.ssh_port=2222 if v.ssh_enabled else None
        if v.profile.get("secure"):
            state=v.path/"tpm";state.mkdir(mode=0o700,exist_ok=True)
            sock=v.path/"tpm.sock";sock.unlink(missing_ok=True)
            v.tpm=await asyncio.create_subprocess_exec("swtpm","socket","--tpm2","--tpmstate",f"dir={state}","--ctrl",f"type=unixio,path={sock},mode=0600","--flags","not-need-init,startup-clear",stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            for _ in range(100):
                if sock.is_socket():break
                if v.tpm.returncode is not None:break
                await asyncio.sleep(.1)
            if not sock.is_socket():
                await self._stop(v);raise CloudError("TPM emulator failed.")
            args+=["-global","driver=cfi.pflash01,property=secure,value=on","-chardev",f"socket,id=chrtpm,path={sock}","-tpmdev","emulator,id=tpm0,chardev=chrtpm","-device","tpm-tis,tpmdev=tpm0"]
        v.socket.unlink(missing_ok=True)
        v.qmp.unlink(missing_ok=True)
        v.error=""
        v.generation+=1
        self.tickets.clear()
        try:
            if network_id:
                setup=await asyncio.create_subprocess_exec("sudo","-n",helper,"setup",network_id,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                out,err=await setup.communicate()
                if setup.returncode:
                    v.network_id=None
                    raise CloudError("Guest network setup failed: "+err.decode(errors="replace")[-500:])
                v.network_id=network_id
                v.ssh_host=out.decode().strip()
                import ipaddress
                if ipaddress.ip_address(v.ssh_host) not in ipaddress.ip_network("10.252.0.0/16"):
                    raise CloudError("Unexpected guest network address.")
            nic_model = "e1000e" if v.profile.get("id") == "windows-11" else "virtio-net-pci"
            nic=f"user,model={nic_model},restrict=off,ipv6=off"
            if v.ssh_enabled:nic+=f",hostfwd=tcp:{v.ssh_host}:{v.ssh_port}-:22"
            idx=args.index("-nic");args[idx:idx+2]=["-nic",nic]
            pidfile=v.path/"qemu.pid";pidfile.unlink(missing_ok=True)
            args += ["-pidfile",str(pidfile)]
            with (v.path/"qemu.log").open("wb") as log:
                v.proc=await asyncio.create_subprocess_exec("sudo","-n",helper,"enter",v.network_id,*args,stdin=asyncio.subprocess.DEVNULL,stdout=log,stderr=log)
            for _ in range(100):
                if v.proc.returncode is not None:
                    print((v.path/"qemu.log").read_text(errors="replace")[-3000:],flush=True)
                    raise CloudError("QEMU could not boot. See the launcher terminal.")
                if v.socket.is_socket() and pidfile.is_file():
                    v.qemu_pid=int(pidfile.read_text().strip())
                    v.sample()
                    v.state="running"
                    v.last=time.monotonic()
                    return
                await asyncio.sleep(.2)
            raise CloudError("VNC socket did not become ready.")
        except BaseException:
            await self._stop(v)
            raise

    async def _stop(self,v=None):
        v=v or self.vm
        if not v:
            return
        v.sample()
        proc=v.proc
        v.generation+=1
        self.tickets.clear()
        if proc is not None and proc.returncode is None:
            try:
                if v.qemu_pid: os.kill(v.qemu_pid,15)
                else: proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(),8)
            except asyncio.TimeoutError:
                if v.qemu_pid:
                    try: os.kill(v.qemu_pid,9)
                    except ProcessLookupError: pass
                else: proc.kill()
                await proc.wait()
        v.proc=None
        if v.tpm and v.tpm.returncode is None:
            v.tpm.terminate()
            try: await asyncio.wait_for(v.tpm.wait(),5)
            except asyncio.TimeoutError: v.tpm.kill();await v.tpm.wait()
        v.tpm=None
        v.qemu_pid=None
        if v.network_id:
            cleanup=await asyncio.create_subprocess_exec("sudo","-n","/usr/local/sbin/chmod777-guest-network","cleanup",v.network_id)
            if await cleanup.wait():raise CloudError("Guest network cleanup failed; administrator intervention required.")
            v.network_id=None
        v.ssh_host="127.0.0.1"
        v.ssh_port=None
        v.state="stopped"
        v.last=time.monotonic()
        v.socket.unlink(missing_ok=True)
        v.qmp.unlink(missing_ok=True)

    async def qmp_command(self,v,command):
        # Fixed commands only; no guest or browser-supplied monitor text.
        if command not in ("system_powerdown","system_reset","stop","cont"):raise CloudError("Unsupported VM control.")
        reader,writer=await asyncio.wait_for(asyncio.open_unix_connection(str(v.qmp)),3)
        async def reply():
            for _ in range(20):
                message=json.loads(await asyncio.wait_for(reader.readline(),3))
                if "return" in message or "error" in message:return message
            raise CloudError("VM control reply unavailable.")
        try:
            hello=json.loads(await asyncio.wait_for(reader.readline(),3))
            if "QMP" not in hello:raise CloudError("VM control protocol unavailable.")
            writer.write(b'{"execute":"qmp_capabilities"}\r\n');await writer.drain()
            if "error" in await reply():raise CloudError("VM monitor authorization failed.")
            writer.write((json.dumps({"execute":command})+"\r\n").encode());await writer.drain()
            if "error" in await reply():raise CloudError("VM control rejected.")
        finally:
            writer.close();await writer.wait_closed()

    async def action(self,vid,action):
        async with self.lock:
            v=self.require(vid)
            if action=="start":
                await self._start(v)
            elif action=="stop":
                await self._stop(v)
            elif action=="shutdown":
                if v.state=="paused":
                    await self.qmp_command(v,"cont");v.state="running"
                if v.state!="running":raise CloudError("VM is not running.")
                await self.qmp_command(v,"system_powerdown")
                try:await asyncio.wait_for(v.proc.wait(),30)
                except asyncio.TimeoutError:raise CloudError("Guest did not shut down. Use Force stop if needed.")
                await self._stop(v)
            elif action in ("pause","resume","restart"):
                if action=="resume" and v.state!="paused" or action in ("pause","restart") and v.state!="running":raise CloudError("Invalid VM state.")
                v.sample()
                await self.qmp_command(v,{"pause":"stop","resume":"cont","restart":"system_reset"}[action])
                v.state="paused" if action=="pause" else "running"
                v.last=time.monotonic()
                if action=="restart":v.generation+=1
            elif action=="delete":
                if v.state!="stopped" or v.connected:
                    raise CloudError("Power off and disconnect the VM before deleting it.")
                v.sample()
                self.retired+=v.cost
                shutil.rmtree(v.path)
                self.vms.pop(v.id,None)
                self.tickets.clear()
            else:
                raise CloudError("Unknown operation.")

    async def watch(self):
        while True:
            await asyncio.sleep(1)
            async with self.lock:
                for v in list(self.vms.values()):
                    v.sample()
                    if v.state in ("running","paused") and free_gib()<15:
                        await self._stop(v)
                        v.error="Powered off to protect remaining disk space."

def make_app(cloud,static,launch_token,session_token):
    expires=time.monotonic()+12*3600
    used=False
    def logged(req):
        value=req.cookies.get(COOKIE,"")
        return time.monotonic()<expires and hmac.compare_digest(value.encode(),session_token.encode())

    @web.middleware
    async def boundary(req,handler):
        if req.headers.get("Host")!=HOST:
            raise web.HTTPForbidden(text="Local origin required.")
        if req.method!="GET" or req.headers.get("Upgrade","").lower()=="websocket":
            if req.headers.get("Origin")!=ORIGIN:
                raise web.HTTPForbidden(text="Invalid origin.")
        if req.path.startswith("/api/") and req.path!="/api/login" and not logged(req):
            return web.json_response(dict(error="Local operator session required. Restart the launcher."),status=401)
        try:
            res=await handler(req)
        except CloudError as exc:
            res=web.json_response(dict(error=str(exc)),status=400)
        except (OSError,subprocess.SubprocessError,ValueError) as exc:
            print(type(exc).__name__,str(exc),flush=True)
            res=web.json_response(dict(error="Local runtime operation failed. See launcher terminal."),status=500)
        if not res.prepared:
            res.headers["Cache-Control"]="no-store"
            res.headers["X-Content-Type-Options"]="nosniff"
            res.headers["Referrer-Policy"]="no-referrer"
            res.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' ws://"+HOST+"; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"
        return res

    app=web.Application(middlewares=[boundary],client_max_size=16384)
    async def login(req):
        nonlocal used
        body=await req.json()
        candidate=body.get("token","") if isinstance(body,dict) else ""
        if used or not isinstance(candidate,str) or not hmac.compare_digest(candidate.encode(),launch_token.encode()):
            raise web.HTTPForbidden(text="Invalid or consumed launch link.")
        used=True
        cloud.boot=time.monotonic()
        response=web.json_response({"ok":True})
        response.set_cookie(COOKIE,session_token,httponly=True,samesite="Strict",path="/",max_age=12*3600)
        return response
    async def overview(req):
        async with cloud.lock:
            return web.json_response(cloud.view())
    async def create(req):
        b=await req.json()
        if not isinstance(b,dict) or set(b)!={"os_id","name"}:
            raise CloudError("Invalid VM request.")
        await cloud.create(b["os_id"],b["name"])
        return web.json_response(cloud.view())
    async def action(req):
        await cloud.action(req.match_info["id"],req.match_info["action"])
        return web.json_response(cloud.view())
    async def ticket(req):
        async with cloud.lock:
            v=cloud.require(req.match_info["id"])
            if v.state!="running" or v.connected:
                raise CloudError("VM not running or console already connected.")
            cloud.tickets.clear()
            code=secrets.token_urlsafe(32)
            cloud.tickets[code]=(v.id,v.generation,time.monotonic()+25)
            return web.json_response({"ticket":code})
    async def vnc(req):
        protocols=[p.strip() for p in req.headers.get("Sec-WebSocket-Protocol","").split(",")]
        if len(protocols)!=2 or protocols[0]!="binary" or not protocols[1].startswith("ticket."):
            raise web.HTTPForbidden()
        async with cloud.lock:
            v=cloud.require(req.match_info["id"])
            record=cloud.tickets.pop(protocols[1][7:],None)
            if not record or record[:2]!=(v.id,v.generation) or record[2]<time.monotonic() or v.state!="running" or v.connected:
                raise web.HTTPForbidden()
            reader,writer=await asyncio.open_unix_connection(str(v.socket))
            v.connected=True
            generation=v.generation
        ws=web.WebSocketResponse(protocols=("binary",),max_msg_size=1024*1024,heartbeat=20,compress=False)
        tasks=[]
        try:
            await ws.prepare(req)
            async def outbound():
                while data:=await reader.read(65536):
                    await ws.send_bytes(data)
            async def inbound():
                async for msg in ws:
                    if msg.type!=WSMsgType.BINARY:
                        break
                    writer.write(msg.data)
                    await writer.drain()
            async def guard():
                while logged(req) and v.generation==generation and v.state=="running":
                    await asyncio.sleep(.5)
            tasks=[asyncio.create_task(f()) for f in (outbound,inbound,guard)]
            await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            v.connected=False
            await ws.close()
        return ws
    async def index(req):
        return web.FileResponse(static/"index.html")
    app.router.add_post("/api/login",login)
    app.router.add_get("/api/overview",overview)
    app.router.add_post("/api/vm",create)
    app.router.add_post("/api/vm/{id}/ticket",ticket)
    app.router.add_post("/api/vm/{id}/{action:start|stop|delete}",action)
    app.router.add_get("/api/vm/{id}/vnc",vnc)
    app.router.add_get("/",index)
    app.router.add_static("/assets/",static/"assets",follow_symlinks=False)
    return app

async def main():
    if os.geteuid()==0:
        raise CloudError("Run with your normal WSL user.")
    static=PROJECT/"frontend"/"dist-integrated"
    if not (static/"index.html").is_file():
        raise CloudError("Website build missing. Use the Windows launcher.")
    launch=secrets.token_urlsafe(32)
    session=secrets.token_urlsafe(32)
    stop=asyncio.Event()
    loop=asyncio.get_running_loop()
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
        loop.add_signal_handler(sig,stop.set)
    with tempfile.TemporaryDirectory(prefix="chmod777-cloud-",dir="/tmp") as td:
        cloud=Cloud(MASTER_ROOT,Path(td))
        runner=web.AppRunner(make_app(cloud,static,launch,session),access_log=None,shutdown_timeout=3)
        await runner.setup()
        try:
            await web.TCPSite(runner,"127.0.0.1",PORT).start()
            watch=asyncio.create_task(cloud.watch())
            podman=asyncio.create_task(cloud.podman_probe())
            url=ORIGIN+"/#"+launch
            print("\nProject Cloud live dashboard: "+url,flush=True)
            print("Opening the browser. Ctrl+C powers off and discards session VMs.\n",flush=True)
            try:
                subprocess.Popen(["cmd.exe","/c","start","",url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            except OSError:
                print("If the browser does not open, use the URL above.",flush=True)
            await stop.wait()
        finally:
            for t in [locals().get("watch"),locals().get("podman")]:
                if t:
                    t.cancel()
                    await asyncio.gather(t,return_exceptions=True)
            async with cloud.lock:
                await cloud._stop()
            await runner.cleanup()

if __name__=="__main__":
    try:
        asyncio.run(main())
    except (CloudError,OSError) as e:
        raise SystemExit(f"Integrated cloud stopped: {e}")
