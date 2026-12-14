"""Privileged Linux worker candidate; never import into public gateway or expose to HTTP.

Only trusted inventory may supply allocations and reservations. The existing mock
NetworkManager remains unchanged until live acceptance and orchestration are agreed.
"""
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv4Address
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring, fromstring
import hashlib, json, os, re, subprocess, sys
from .network_manager import uid, NetworkError
from .network_monitor import utc_now

PRIVATE = tuple(map(IPv4Network, ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')))
BLOCKED = tuple(map(IPv4Network, ('0.0.0.0/8','10.0.0.0/8','100.64.0.0/10','127.0.0.0/8','169.254.0.0/16','172.16.0.0/12','192.0.0.0/24','192.0.2.0/24','192.168.0.0/16','198.18.0.0/15','198.51.100.0/24','203.0.113.0/24','224.0.0.0/3')))

def fail(message):
    raise NetworkError('NETWORK_ENFORCEMENT_UNAVAILABLE',message)

@dataclass(frozen=True)
class Reservation:
    vm_id: str
    mac: str
    ip: str

@dataclass(frozen=True)
class TenantPlan:
    network_id: str
    owner_id: str
    subnet: str
    reservations: tuple[Reservation,...] = ()
    same_tenant: bool = False
    def __post_init__(self):
        uid(self.network_id); uid(self.owner_id)
        n=IPv4Network(self.subnet)
        if n.prefixlen!=24 or not any(n.subnet_of(x) for x in PRIVATE): raise ValueError('Private /24 required')
        if type(self.same_tenant) is not bool: raise ValueError('Invalid isolation mode')
        seen=[set(),set(),set()]
        for r in self.reservations:
            vm=uid(r.vm_id); ip=IPv4Address(r.ip); mac=r.mac.lower()
            if not re.fullmatch(r'[0-9a-f]{2}(:[0-9a-f]{2}){5}',mac) or int(mac[:2],16)&1 or mac=='00:00:00:00:00:00': raise ValueError('Invalid MAC')
            if not n.network_address+10<=ip<=n.broadcast_address-1: raise ValueError('Reservation outside guest range')
            for s,v in zip(seen,(vm,mac,ip)):
                if v in s: raise ValueError('Duplicate reservation')
                s.add(v)
    @property
    def bridge(self): return f'c7{int(IPv4Network(self.subnet).network_address):08x}'
    @property
    def name(self): return 'c7-'+uid(self.network_id)
    @property
    def gateway(self): return str(IPv4Network(self.subnet).network_address+1)
    def network_xml(self):
        root=Element('network'); SubElement(root,'name').text=self.name; SubElement(root,'uuid').text=uid(self.network_id)
        SubElement(root,'forward',mode='nat'); SubElement(root,'bridge',name=self.bridge,stp='on',delay='0')
        SubElement(root,'port',isolated='no' if self.same_tenant else 'yes')
        ip=SubElement(root,'ip',address=self.gateway,netmask='255.255.255.0')
        if self.reservations:
            dhcp=SubElement(ip,'dhcp')
            for r in self.reservations: SubElement(dhcp,'host',mac=r.mac.lower(),ip=r.ip)
        return tostring(root,encoding='unicode')
    def interface_xml(self, vm_id):
        r=next((r for r in self.reservations if uid(r.vm_id)==uid(vm_id)),None)
        if not r: fail('VM has no trusted reservation')
        root=Element('interface',type='network'); SubElement(root,'mac',address=r.mac.lower()); SubElement(root,'source',network=self.name)
        SubElement(root,'model',type='virtio'); SubElement(root,'port',isolated='no' if self.same_tenant else 'yes')
        f=SubElement(root,'filterref',filter='clean-traffic'); SubElement(f,'parameter',name='IP',value=r.ip)
        return tostring(root,encoding='unicode')


def render_rules(plans, *, uplink, approved_egress=(), management=()):
    """Default-deny all c7* bridges, including unknown/stale networks. Public egress only."""
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}',uplink) or uplink.startswith('c7') or uplink=='lo': raise ValueError('Invalid uplink')
    plans=tuple(plans); nets=[IPv4Network(p.subnet) for p in plans]
    if len(set(nets))!=len(nets) or len({p.network_id for p in plans})!=len(plans) or len({p.owner_id for p in plans})!=len(plans): raise ValueError('Overlapping or duplicate inventory')
    if len({r.mac.lower() for p in plans for r in p.reservations})!=sum(len(p.reservations) for p in plans): raise ValueError('Duplicate MAC across tenants')
    approved=tuple(map(IPv4Network,approved_egress)); denied=tuple(map(IPv4Network,management))+BLOCKED
    if any(a.overlaps(b) for a in approved for b in denied): raise ValueError('Egress overlaps a protected destination')
    if any(n.overlaps(m) for n in nets for m in map(IPv4Network,management)): raise ValueError('Tenant overlaps management')
    # add/delete/add is a single nft transaction, touching only our tables.
    lines=['add table inet chmod777_guard','delete table inet chmod777_guard','add table bridge chmod777_l2','delete table bridge chmod777_l2',
           'table inet chmod777_guard {',' chain input { type filter hook input priority -10; policy accept;',
           '  iifname "c7*" meta nfproto ipv6 drop','  iifname "c7*" ct state invalid drop']
    for p in plans:
        b=p.bridge; g=p.gateway
        lines += [f'  iifname "{b}" ip daddr {{ 255.255.255.255, {g} }} udp sport 68 udp dport 67 accept',
                  f'  iifname "{b}" ip saddr {p.subnet} ip daddr {g} udp dport 53 accept',f'  iifname "{b}" ip saddr {p.subnet} ip daddr {g} tcp dport 53 accept',
                  f'  iifname "{b}" ip saddr {p.subnet} ct direction reply ct state established accept']
    lines += ['  iifname "c7*" drop',' }',' chain forward { type filter hook forward priority -10; policy accept;',
              '  iifname "c7*" meta nfproto ipv6 drop','  oifname "c7*" meta nfproto ipv6 drop',
              '  iifname "c7*" ct state invalid drop','  oifname "c7*" ct state invalid drop','  iifname "c7*" ct status dnat drop']
    for p in plans:
        b=p.bridge
        if p.same_tenant: lines.append(f'  iifname "{b}" oifname "{b}" ip saddr {p.subnet} ip daddr {p.subnet} accept')
    lines += ['  iifname "c7*" oifname "c7*" drop','  iifname "c7*" fib daddr type local drop']
    for d in sorted(set(denied),key=str): lines.append(f'  iifname "c7*" ip daddr {d} drop')
    for p in plans:
        for a in approved:
            lines += [f'  iifname "{p.bridge}" oifname "{uplink}" ip saddr {p.subnet} ip daddr {a} ct state {{ new, established }} accept',
                      f'  iifname "{uplink}" oifname "{p.bridge}" ip saddr {a} ip daddr {p.subnet} ct direction reply ct state established accept']
    lines += ['  iifname "c7*" drop','  oifname "c7*" drop',' }','}', 'table bridge chmod777_l2 {',
              ' chain input { type filter hook input priority -200; policy accept;','  meta ibrname "c7*" ether type != { ip, arp } drop',' }',
              ' chain forward { type filter hook forward priority -200; policy accept;','  meta ibrname "c7*" ether type != { ip, arp } drop']
    for p in plans:
        if p.same_tenant: lines.append(f'  meta ibrname "{p.bridge}" meta obrname "{p.bridge}" accept')
    lines += ['  meta ibrname "c7*" drop','  meta obrname "c7*" drop',' }','}']
    return '\n'.join(lines)+'\n'

class LinuxNetworkWorker:
    """Root-owned single operator; no shell, no user-supplied commands or file paths."""
    def __init__(self):
        if sys.platform!='linux' or os.geteuid()!=0: fail('Dedicated authorized Linux root worker required')
    @staticmethod
    def _run(tool,*args,data=None):
        paths={'virsh':'/usr/bin/virsh','nft':'/usr/sbin/nft','ip':'/usr/sbin/ip'}
        try:
            return subprocess.run([paths[tool],*args],input=data,text=True,capture_output=True,check=True,timeout=20,env={'PATH':'/usr/sbin:/usr/bin','LC_ALL':'C'}).stdout
        except (OSError,subprocess.SubprocessError): fail(f'{tool} operation failed')
    def virsh(self,*args): return self._run('virsh','-c','qemu:///system',*args)
    def rules_digest(self):
        # No counters in our rules. Drop volatile handles if present.
        def clean(x):
            if isinstance(x,dict): return {k:clean(v) for k,v in x.items() if k not in ('handle','metainfo')}
            if isinstance(x,list): return [clean(v) for v in x if not (isinstance(v,dict) and 'metainfo' in v)]
            return x
        data=[clean(json.loads(self._run('nft','-j','list','table',family,table))) for family,table in [('inet','chmod777_guard'),('bridge','chmod777_l2')]]
        return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    def apply_policy(self,plans,*,uplink,approved_egress=(),management=()):
        rules=render_rules(plans,uplink=uplink,approved_egress=approved_egress,management=management)
        self._run('nft','-c','-f','-',data=rules)
        self._run('nft','-f','-',data=rules)
        return self.rules_digest()
    def create_tenant_network(self,plan,*,policy_digest):
        if not policy_digest or self.rules_digest()!=policy_digest: fail('Approved policy missing or changed')
        if plan.same_tenant: fail('Same-tenant mode requires live spoofing acceptance first')
        # Reject existing names/UUIDs rather than overwrite. Also require clean-traffic.
        if plan.name in self.virsh('net-list','--all','--name').splitlines() or uid(plan.network_id) in self.virsh('net-list','--all','--uuid').splitlines(): fail('Network already exists; reconcile first')
        self.virsh('nwfilter-dumpxml','clean-traffic')
        routes=json.loads(self._run('ip','-j','-4','route','show','table','all'))
        if any(r.get('dst') not in (None,'default') and IPv4Network(r['dst'],strict=False).overlaps(IPv4Network(plan.subnet)) for r in routes): fail('Subnet overlaps existing host route')
        # Define through stdin, not caller-selected paths. No autostart before boot-order review.
        self._run('virsh','-c','qemu:///system','net-define','/dev/stdin',data=plan.network_xml())
        try:
            if self.rules_digest()!=policy_digest: fail('Policy changed before start')
            self.virsh('net-start',uid(plan.network_id))
        except Exception:
            # Inactive definition may remain for safe operator reconciliation.
            raise
    def get_network_metrics(self,plan):
        base=Path('/sys/class/net')/plan.bridge
        try:
            return {'network_id':uid(plan.network_id),'interface':plan.bridge,'interface_status':(base/'operstate').read_text().strip(),'rx_bytes':int((base/'statistics/rx_bytes').read_text()),'tx_bytes':int((base/'statistics/tx_bytes').read_text()),'timestamp':utc_now(),'simulated':False}
        except OSError: fail('Interface metrics unavailable')
    def get_vm_network(self,plan,vm_id):
        r=next((r for r in plan.reservations if uid(r.vm_id)==uid(vm_id)),None)
        if not r: fail('VM not assigned')
        # Check live domain NIC identity and fixed reservation; no guest-agent ownership claim.
        root=fromstring(self.virsh('dumpxml',uid(vm_id)))
        expected=fromstring(plan.interface_xml(vm_id))
        def signature(n):
            return (n.find('mac').get('address'),n.find('source').get('network'),n.find('filterref').get('filter'),[(p.get('name'),p.get('value')) for p in n.findall('filterref/parameter')])
        if not any(signature(n)==signature(expected) for n in root.findall('./devices/interface') if n.find('mac') is not None and n.find('source') is not None and n.find('filterref') is not None): fail('Live NIC does not match trusted assignment')
        return {'vm_id':uid(vm_id),'network_id':uid(plan.network_id),'mac':r.mac.lower(),'reserved_ip':r.ip,'private_ip':None,'timestamp':utc_now(),'simulated':False}
    def delete_tenant_network(self,plan):
        # Caller must release all resources and pass a fresh empty plan; verify no domain references.
        if plan.reservations: fail('Reservations remain')
        for domain in self.virsh('list','--all','--uuid').splitlines():
            if not domain.strip(): continue
            root=fromstring(self.virsh('dumpxml',uid(domain)))
            if any(x.get('network')==plan.name or x.get('bridge')==plan.bridge for x in root.findall('./devices/interface/source')): fail('Domain still references network')
        root=fromstring(self.virsh('net-dumpxml',uid(plan.network_id)))
        if root.findtext('name')!=plan.name or root.find('bridge').get('name')!=plan.bridge: fail('Network identity mismatch')
        if uid(plan.network_id) in self.virsh('net-list','--uuid').splitlines(): self.virsh('net-destroy',uid(plan.network_id))
        self.virsh('net-undefine',uid(plan.network_id))
    def get_host_network(self):
        data=json.loads(self._run('ip','-j','-4','addr','show'))
        return {'timestamp':utc_now(),'simulated':False,'interfaces':[{'interface':i['ifname'],'interface_status':i.get('operstate'),'private_ips':[a['local'] for a in i.get('addr_info',[]) if any(IPv4Address(a['local']) in p for p in PRIVATE)]} for i in data]}
    def reconcile_networks(self,plans,*,policy_digest):
        names=set(self.virsh('net-list','--all','--name').splitlines()); active=set(self.virsh('net-list','--name').splitlines()); expected={p.name for p in plans}
        return {'timestamp':utc_now(),'missing':sorted(expected-names),'inactive':sorted(expected-active),'unexpected':sorted(n for n in names-expected if n.startswith('c7-')),'policy_matches':bool(policy_digest and self.rules_digest()==policy_digest),'simulated':False}
