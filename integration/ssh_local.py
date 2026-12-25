"""Local hypervisor-backed SSH trust bootstrap. Never trust a routed hostname."""
import asyncio, os, re
from pathlib import Path
from integration.local_cloud import CloudError

def qemu_owns_listener(pid:int,port:int,proc_root=Path("/proc"),host="127.0.0.1"):
    """Match the exact loopback listening TCP inode to an FD of the live QEMU PID."""
    if type(pid) is not int or pid<1 or type(port) is not int or not 1024<=port<=65535:return False
    import socket
    address=socket.inet_aton(host)[::-1].hex().upper()
    base=proc_root/str(pid)
    try:
        fds=set()
        for p in (base/"fd").iterdir():
            try:
                m=re.fullmatch(r"socket:\[(\d+)\]",os.readlink(p))
                if m:fds.add(m[1])
            except OSError:pass
        for line in (base/"net/tcp").read_text().splitlines()[1:]:
            fields=line.split()
            if len(fields)>9 and fields[1]==f"{address}:{port:04X}" and fields[3]=="0A" and fields[9] in fds:return True
    except OSError:pass
    return False

def ssh_handshake_timeout(v):
    """FreeBSD can take over 15 seconds to exchange its SSH banner on restricted SLIRP."""
    return 60 if v.profile.get("id") == "freebsd" else 15

async def pinned_guest_key(v):
    """Trust first key only over the verified QEMU-owned, restricted local forward.
    Later changes are denied; no automatic repinning or public connection.
    """
    import asyncssh
    proc=v.proc;port=v.ssh_port;generation=v.generation
    def trusted():
        return v.proc is proc and proc is not None and proc.returncode is None and v.generation==generation and v.state=="running" and qemu_owns_listener(getattr(v,"qemu_pid",None) or proc.pid,port,host=getattr(v,"ssh_host","127.0.0.1"))
    if not trusted():raise CloudError("Guest SSH listener could not be verified.")
    pin=v.path/"ssh-host.pub"
    if pin.is_file():
        key=asyncssh.read_public_key(str(pin))
        if not trusted():raise CloudError("Guest changed during SSH authorization.")
        return key
    try:
        key=await asyncio.wait_for(asyncssh.get_server_host_key(getattr(v,"ssh_host","127.0.0.1"),port,config=None,server_host_key_algs=["ssh-ed25519"]),ssh_handshake_timeout(v))
    except (OSError,TimeoutError,asyncssh.Error):raise CloudError("Guest SSH is not ready; finish booting and firstboot provisioning.") from None
    if not key or not trusted():raise CloudError("Guest SSH identity could not be verified.")
    try:
        fd=os.open(pin,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as f:f.write(key.export_public_key())
    except FileExistsError:
        key=asyncssh.read_public_key(str(pin))
    return key
