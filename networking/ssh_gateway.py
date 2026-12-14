"""AsyncSSH PTY adapter. Only a trusted inventory and provisioned host key can select the target."""
import asyncio, ipaddress
from .network_manager import NetworkError


def validate_ssh(guest):
    try:
        ip=ipaddress.IPv4Address(guest.ssh_ip); net=ipaddress.IPv4Network(guest.ssh_subnet)
        if not any(net.subnet_of(p) for p in map(ipaddress.IPv4Network,('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))): raise ValueError()
        if ip not in net or ip in (net.network_address,net.broadcast_address,net.network_address+1): raise ValueError()
        if not guest.ssh_username or not guest.ssh_host_key: raise ValueError()
    except (ValueError,TypeError,AttributeError): raise NetworkError('INVALID_ENDPOINT','Approved SSH endpoint unavailable') from None
    return str(ip)

class SSHTransport:
    def __init__(self,connection,process): self.connection=connection; self.process=process
    async def read(self): return await self.process.stdout.read(65536)
    async def write(self,data): self.process.stdin.write(data); await self.process.stdin.drain()
    async def resize(self,cols,rows): self.process.change_terminal_size(cols,rows)
    async def close(self): self.connection.close(); await self.connection.wait_closed()

async def open_ssh(guest, key_provider):
    ip=validate_ssh(guest)
    import asyncssh
    host_key=asyncssh.import_public_key(guest.ssh_host_key)
    key=key_provider(guest.vm_id,guest.owner_id)
    if not key: raise NetworkError('CREDENTIAL_UNAVAILABLE','Approved guest key unavailable')
    try:
        conn=await asyncssh.connect(ip,port=22,username=guest.ssh_username,known_hosts=([host_key],[],[]),client_keys=[key],agent_path=None,config=None,preferred_auth=['publickey'],connect_timeout=10,login_timeout=10)
    except asyncssh.HostKeyNotVerifiable:
        raise NetworkError('SSH_HOST_KEY_REJECTED','SSH host key verification failed') from None
    try:
        proc=await conn.create_process(term_type='xterm-256color',term_size=(80,24),encoding=None,stderr=asyncssh.STDOUT)
        return SSHTransport(conn,proc)
    except BaseException:
        conn.close(); await conn.wait_closed(); raise
