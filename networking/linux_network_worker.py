"""Privileged Linux worker candidate; never import into public gateway or expose to HTTP.

Only trusted inventory may supply allocations and reservations. The existing mock
NetworkManager remains unchanged until live acceptance and orchestration are agreed.
"""
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv4Address
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring, fromstring, ParseError
import hashlib, json, os, re, subprocess, sys, stat, tempfile
from dataclasses import asdict
from datetime import datetime, timezone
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
    # The privileged operator owns this directory; never use a tenant-controlled path.
    policy_directory = Path('/var/lib/chmod777-network')
    def _manifest_path(self):
        d=self.policy_directory
        d.mkdir(mode=0o700,parents=True,exist_ok=True)
        st=d.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o077:
            fail('Policy directory must be private and root-owned')
        return d/'policy.json'
    @staticmethod
    def _plan_record(plan):
        # JSON normalization also canonicalizes tuple/list representation.
        return json.loads(json.dumps(asdict(plan),sort_keys=True))
    def _read_manifest(self):
        try:
            p=self._manifest_path()
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'r',encoding='utf-8') as f:
                st=os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o077 or st.st_size>2_000_000:
                    fail('Untrusted policy manifest')
                return json.load(f)
        except (OSError,ValueError): fail('Approved policy manifest unavailable')
    def _write_manifest(self,manifest):
        p=self._manifest_path()
        fd,name=tempfile.mkstemp(dir=p.parent,prefix='.policy-')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                json.dump(manifest,f,sort_keys=True); f.flush(); os.fsync(f.fileno())
            os.replace(name,p)
            dfd=os.open(p.parent,os.O_DIRECTORY)
            try: os.fsync(dfd)
            finally: os.close(dfd)
        finally:
            if os.path.exists(name): os.unlink(name)
    def assert_approved(self,plan,policy_digest):
        if not policy_digest or self.rules_digest()!=policy_digest:
            fail('Approved policy missing or changed')
        manifest=self._read_manifest()
        if not isinstance(manifest,dict) or manifest.get('version')!=1 or manifest.get('blocked',False) or manifest.get('digest')!=policy_digest or not isinstance(manifest.get('plans'),list) or self._plan_record(plan) not in manifest['plans']:
            fail('Network is not in current approved policy inventory')
    @staticmethod
    def _run(tool,*args,data=None):
        paths={'virsh':'/usr/bin/virsh','nft':'/usr/sbin/nft','ip':'/usr/sbin/ip'}
        try:
            return subprocess.run([paths[tool],*args],input=data,text=True,capture_output=True,check=True,timeout=20,env={'PATH':'/usr/sbin:/usr/bin','LC_ALL':'C','TZ':'UTC'}).stdout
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
        plans=tuple(plans)
        rules=render_rules(plans,uplink=uplink,approved_egress=approved_egress,management=management)
        self._run('nft','-c','-f','-',data=rules)
        # Invalidate old approval before changing live rules. A failed apply remains denied.
        self._write_manifest({'version':1,'digest':None,'plans':[]})
        self._run('nft','-f','-',data=rules)
        digest=self.rules_digest()
        self._write_manifest({'version':1,'digest':digest,'plans':[self._plan_record(p) for p in plans]})
        return digest
    def create_tenant_network(self,plan,*,policy_digest):
        self.assert_approved(plan,policy_digest)
        if plan.same_tenant: fail('Same-tenant mode requires live spoofing acceptance first')
        # Reject existing names/UUIDs rather than overwrite. Also require clean-traffic.
        if plan.name in self.virsh('net-list','--all','--name').splitlines() or uid(plan.network_id) in self.virsh('net-list','--all','--uuid').splitlines(): fail('Network already exists; reconcile first')
        self.virsh('nwfilter-dumpxml','clean-traffic')
        routes=json.loads(self._run('ip','-j','-4','route','show','table','all'))
        if any(r.get('dst') not in (None,'default') and IPv4Network(r['dst'],strict=False).overlaps(IPv4Network(plan.subnet)) for r in routes): fail('Subnet overlaps existing host route')
        # Define through stdin, not caller-selected paths. No autostart before boot-order review.
        self._run('virsh','-c','qemu:///system','net-define','/dev/stdin',data=plan.network_xml())
        try:
            self.assert_approved(plan,policy_digest)
            self.virsh('net-start',uid(plan.network_id))
        except Exception:
            # Inactive definition may remain for safe operator reconciliation.
            raise
    def get_network_metrics(self,plan):
        base=Path('/sys/class/net')/plan.bridge
        try:
            return {'network_id':uid(plan.network_id),'interface':plan.bridge,'interface_status':(base/'operstate').read_text().strip(),'rx_bytes':int((base/'statistics/rx_bytes').read_text()),'tx_bytes':int((base/'statistics/tx_bytes').read_text()),'timestamp':utc_now(),'simulated':False}
        except OSError: fail('Interface metrics unavailable')
    def get_vm_network(self,plan,vm_id,*,inactive=False):
        r=next((r for r in plan.reservations if uid(r.vm_id)==uid(vm_id)),None)
        if not r: fail('VM not assigned')
        # Check live domain NIC identity and fixed reservation; no guest-agent ownership claim.
        root=fromstring(self.virsh('dumpxml',uid(vm_id),*(['--inactive'] if inactive else [])))
        expected=fromstring(plan.interface_xml(vm_id))
        # V1 supports exactly one approved NIC; reject any extra interface or hostdev.
        interfaces=root.findall('./devices/interface')
        if len(interfaces)!=1 or root.findall('./devices/hostdev'):
            fail('Unsupported additional device or network interface')
        def signature(n):
            mac,source,fil,port=(n.find(k) for k in ('mac','source','filterref','port'))
            if any(v is None for v in (mac,source,fil,port)):
                fail('Required NIC security attributes missing')
            if n.get('type')!='network' or source.get('bridge') or source.get('dev') or n.find('virtualport') is not None:
                fail('Unauthorized NIC source')
            actual=n.find('actual')
            if actual is not None:
                actual_source=actual.find('source')
                if actual.get('type')!='bridge' or actual_source is None or actual_source.get('bridge')!=plan.bridge: fail('Unexpected resolved NIC source')
            return (mac.get('address','').lower(),source.get('network'),fil.get('filter'),
                    sorted((x.get('name',''),x.get('value','')) for x in fil.findall('parameter')),port.get('isolated'))
        if signature(interfaces[0])!=signature(expected): fail('Live NIC does not match trusted assignment')
        return {'vm_id':uid(vm_id),'network_id':uid(plan.network_id),'mac':r.mac.lower(),'reserved_ip':r.ip,'private_ip':None,'timestamp':utc_now(),'simulated':False}
    def assert_start_allowed(self,plan,vm_id,*,policy_digest):
        # Trusted lifecycle worker must call under its deployment lock before every start.
        self.assert_approved(plan,policy_digest)
        if plan.same_tenant: fail('Same-tenant mode not accepted')
        manifest=self._read_manifest()
        plans=tuple(TenantPlan(x['network_id'],x['owner_id'],x['subnet'],tuple(Reservation(**r) for r in x['reservations']),x['same_tenant']) for x in manifest['plans'])
        if not self.reconcile_networks(plans,policy_digest=policy_digest)['admission_allowed']: fail('Global inventory or firewall policy drift')
        if uid(plan.network_id) not in self.virsh('net-list','--uuid').splitlines(): fail('Approved network inactive')
        self.virsh('nwfilter-dumpxml','clean-traffic')
        return self.get_vm_network(plan,vm_id)
    def get_verified_lease(self,plan,vm_id):
        """A current matching DHCP lease is evidence of assignment, not proof of liveness."""
        result=self.get_vm_network(plan,vm_id)
        result['lease_state']='unavailable'
        try: text=self.virsh('net-dhcp-leases',uid(plan.network_id),'--mac',result['mac'])
        except NetworkError: return result
        result['lease_state']='unconfirmed'
        for line in text.splitlines():
            parts=line.split()
            if len(parts)<5 or parts[2].lower()!=result['mac'] or parts[3]!='ipv4': continue
            try:
                expiry=datetime.strptime(' '.join(parts[:2]),'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
                address,mask=parts[4].split('/')
                if IPv4Address(address)==IPv4Address(result['reserved_ip']) and int(mask)==24 and expiry>datetime.now(timezone.utc):
                    result.update(private_ip=address,lease_state='confirmed',lease_expires_at=expiry.isoformat())
            except (ValueError,TypeError): continue
        return result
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
        plans=tuple(plans)
        names=set(self.virsh('net-list','--all','--name').splitlines()); active=set(self.virsh('net-list','--name').splitlines()); expected={p.name for p in plans}
        try:
            manifest=self._read_manifest()
            matched=bool(policy_digest and self.rules_digest()==policy_digest and manifest.get('version')==1 and not manifest.get('blocked',False) and manifest.get('digest')==policy_digest and sorted(manifest.get('plans',[]),key=lambda x:x['network_id'])==sorted((self._plan_record(p) for p in plans),key=lambda x:x['network_id']))
        except (NetworkError,ValueError,TypeError,KeyError,AttributeError): matched=False
        missing=sorted(expected-names); inactive=sorted(expected-active); unexpected=sorted(n for n in names-expected if n.startswith('c7-'))
        return {'timestamp':utc_now(),'missing':missing,'inactive':inactive,'unexpected':unexpected,'policy_matches':matched,'admission_allowed':matched and not (missing or inactive or unexpected),'simulated':False}


    def reconcile_and_hold(self,plans,*,policy_digest):
        """Explicit trusted operator recovery command; serialize with all lifecycle actions.

        Persist an admission hold before returning a quarantine recommendation. Do not
        automatically destroy networks or guest storage; the host operator must stop or
        isolate affected workloads using the agreed recovery policy. A hold is not packet
        isolation and this method is not a background monitor.
        """
        plans=tuple(plans); suspect=[]
        try:
            report=self.reconcile_networks(plans,policy_digest=policy_digest)
            for p in plans:
                for reservation in p.reservations:
                    try: self.get_vm_network(p,reservation.vm_id)
                    except (NetworkError,ValueError,AttributeError,ParseError): suspect.append(uid(reservation.vm_id))
        except (NetworkError,ValueError,AttributeError,ParseError):
            report={'admission_allowed':False,'policy_matches':False,'inventory_unavailable':True}
        if suspect or not report['admission_allowed']:
            self._write_manifest({'version':1,'digest':None,'blocked':True,'plans':[self._plan_record(p) for p in plans]})
            report['admission_allowed']=False
            report['quarantine_required']=sorted({uid(r.vm_id) for p in plans for r in p.reservations})
        else: report['quarantine_required']=[]
        report['suspect_vm_ids']=sorted(set(suspect));report['quarantine_applied']=False
        return report

    def verify_persistent_nic(self, plan, vm_id):
        return self.get_vm_network(plan, vm_id, inactive=True)

    def verify_network_definition(self, plan):
        """Check both live and persistent network identity and fixed lease set."""
        def check(xml):
            root=fromstring(xml)
            bridge=root.find('bridge'); forward=root.find('forward'); port=root.find('port')
            ips=root.findall('ip')
            if (root.findtext('uuid')!=uid(plan.network_id) or root.findtext('name')!=plan.name or
                bridge is None or bridge.get('name')!=plan.bridge or forward is None or
                forward.get('mode')!='nat' or forward.get('dev') or forward.get('managed') or
                forward.findall('interface') or forward.findall('address') or forward.findall('pf') or
                port is None or port.get('isolated')!=('no' if plan.same_tenant else 'yes') or len(ips)!=1):
                fail('Network definition differs from approved plan')
            ip=ips[0]
            if ip.get('family','ipv4')!='ipv4' or ip.get('address')!=plan.gateway or ip.get('netmask')!='255.255.255.0' or ip.findall('dhcp/range') or root.findall('portgroup') or root.findall('route'):
                fail('Unexpected network addressing or routes')
            actual=[(x.get('mac','').lower(),x.get('ip')) for x in ip.findall('dhcp/host')]
            if sorted(actual)!=sorted((r.mac.lower(),r.ip) for r in plan.reservations): fail('DHCP reservations differ from approved plan')
        try:
            check(self.virsh('net-dumpxml',uid(plan.network_id)))
            check(self.virsh('net-dumpxml',uid(plan.network_id),'--inactive'))
        except (ParseError,ValueError,TypeError,AttributeError): fail('Network definition unavailable or invalid')
        return True

    @staticmethod
    def emergency_rules():
        """Project bridge hold only; no unrelated firewall tables are removed."""
        return '''add table inet chmod777_hold
delete table inet chmod777_hold
add table bridge chmod777_hold_l2
delete table bridge chmod777_hold_l2
table inet chmod777_hold {
 chain input { type filter hook input priority -300; policy accept; iifname "c7*" drop; }
 chain output { type filter hook output priority -300; policy accept; oifname "c7*" drop; }
 chain forward { type filter hook forward priority -300; policy accept; iifname "c7*" drop; oifname "c7*" drop; }
}
table bridge chmod777_hold_l2 {
 chain input { type filter hook input priority -300; policy accept; meta ibrname "c7*" drop; }
 chain output { type filter hook output priority -300; policy accept; meta obrname "c7*" drop; }
 chain forward { type filter hook forward priority -300; policy accept; meta ibrname "c7*" drop; meta obrname "c7*" drop; }
}
'''

    def quarantine_present(self):
        # Unknown status must deny admission. Table presence alone is NOT proof
        # that packets are blocked; the operator must validate effective filtering.
        try:
            data=json.loads(self._run('nft','-j','list','tables'))
            tables={(x['table']['family'],x['table']['name']) for x in data['nftables'] if 'table' in x}
            return bool({('inet','chmod777_hold'),('bridge','chmod777_hold_l2')} & tables)
        except (NetworkError,ValueError,KeyError,TypeError): return True

    def apply_emergency_hold(self):
        rules=self.emergency_rules()
        self._run('nft','-c','-f','-',data=rules)
        self._run('nft','-f','-',data=rules)

    def _last_known_plans(self):
        """Recovery-only snapshot from the private root-owned manifest.

        A blocked snapshot is useful for identifying known guests but is NEVER
        approval. Reject malformed/ambiguous inventory as a whole. Do not guess
        which active domains belong to the project.
        """
        manifest = self._read_manifest()
        if not isinstance(manifest, dict) or manifest.get('version') != 1 or not isinstance(manifest.get('plans'), list):
            fail('Recovery inventory unavailable')
        plans = tuple(TenantPlan(x['network_id'], x['owner_id'], x['subnet'],
                                 tuple(Reservation(**r) for r in x['reservations']), x['same_tenant'])
                      for x in manifest['plans'])
        if [self._plan_record(p) for p in plans] != manifest['plans']:
            fail('Invalid recovery inventory')
        for values in ([uid(p.network_id) for p in plans], [uid(p.owner_id) for p in plans],
                       [p.subnet for p in plans],
                       [uid(r.vm_id) for p in plans for r in p.reservations],
                       [r.mac.lower() for p in plans for r in p.reservations]):
            if len(values) != len(set(values)):
                fail('Ambiguous recovery inventory')
        return plans

    def quarantine_inventory_failure(self):
        """Recover without the ledger; attempt hold even with no usable snapshot."""
        report = {'inventory_unavailable': True, 'policy_matches': False}
        try:
            plans = self._last_known_plans()
            report['recovery_inventory_available'] = True
        except Exception:
            plans = ()
            report['recovery_inventory_available'] = False
        return self.emergency_quarantine(plans, report)

    def emergency_quarantine(self, plans, report=None):
        """Independent best-effort emergency actions; caller holds lifecycle lock.

        Try packet hold and persistent admission block independently. Only suspend
        known active guests. A command exit is not proof of effective isolation.
        Never resume, destroy, delete data, or remove the hold automatically.
        """
        plans = tuple(plans)
        report = dict(report or {})
        report.update(admission_allowed=False, hold_installed=False, suspended=[],
                      already_suspended=[], suspend_failed=[], isolation_verified=False,
                      quarantine_applied=False)
        report['quarantine_required'] = sorted({uid(r.vm_id) for p in plans for r in p.reservations})
        try:
            self.apply_emergency_hold()
            report['hold_installed'] = True
        except Exception:
            report['hold_failed'] = True
        try:
            self._write_manifest({'version':1, 'digest':None, 'blocked':True,
                                  'plans':[self._plan_record(p) for p in plans]})
        except Exception:
            report['manifest_hold_failed'] = True
        try:
            active = {uid(x.strip()) for x in self.virsh('list','--uuid').splitlines() if x.strip()}
        except Exception:
            active = set()
            report['active_inventory_unavailable'] = True
        report['unknown_active_count'] = len(active - set(report['quarantine_required']))
        for vm in report['quarantine_required']:
            if vm not in active:
                continue
            try:
                self.virsh('suspend', vm)
                report['suspended'].append(vm)
            except Exception:
                # Repeated runs may encounter a domain already paused. Confirm
                # its state instead of assuming a failed suspend is harmless.
                try:
                    paused = self.virsh('domstate', vm).strip() == 'paused'
                except Exception:
                    paused = False
                report['already_suspended' if paused else 'suspend_failed'].append(vm)
        return report

    def reconcile_and_quarantine(self, plans, *, policy_digest):
        """Project-bridge hold and suspend known guests on any detected drift."""
        plans = tuple(plans)
        try:
            report = self.reconcile_and_hold(plans, policy_digest=policy_digest)
            if report['admission_allowed']:
                for p in plans:
                    self.verify_network_definition(p)
                    for r in p.reservations:
                        self.verify_persistent_nic(p, r.vm_id)
                self.virsh('nwfilter-dumpxml','clean-traffic')
                if not self.quarantine_present():
                    return {**report, 'hold_installed':False, 'suspended':[], 'isolation_verified':False}
        except Exception:
            report = {'admission_allowed':False, 'reconciliation_failed':True}
        return self.emergency_quarantine(plans, report)
