"""Standalone mock network inventory with durable SQLite allocation and trusted ownership."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4
import re
from .ip_manager import IPManager
from .isolation_manager import IsolationManager
from .network_monitor import NetworkMonitor, utc_now

class NetworkError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)

@dataclass(frozen=True)
class TrustedContext:
    actor_id: str
    active: bool
    permissions: frozenset[str] = frozenset()
    audit_reason: str = ''

def uid(value: str) -> str:
    try:
        if not isinstance(value,str): raise ValueError()
        return str(UUID(value))
    except (ValueError,TypeError,AttributeError):
        raise NetworkError('INVALID_ID','Expected UUID') from None

class NetworkManager:
    def __init__(self, db_path: str, *, mode: str, pool: str='10.240.0.0/16', excluded: tuple[str,...]=()):
        if mode != 'mock':
            raise NetworkError('REAL_ENGINE_UNAVAILABLE','Real enforcement adapter not installed; refusing to run')
        self.db_path = str(Path(db_path)); self.mode=mode
        if db_path == ':memory:': raise ValueError('Use a durable file')
        self.ip = IPManager(pool,excluded)
        Path(db_path).parent.mkdir(parents=True,exist_ok=True)
        with self._tx() as c:
            c.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            import json
            config=json.dumps([str(self.ip.pool),sorted(map(str,self.ip.excluded))])
            c.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',('allocator',config))
            if c.execute("SELECT value FROM settings WHERE key='allocator'").fetchone()[0]!=config:
                raise NetworkError('CONFIG_MISMATCH','Allocator settings differ from persisted inventory')
            c.execute('''CREATE TABLE IF NOT EXISTS networks (network_id TEXT PRIMARY KEY, owner_id TEXT UNIQUE NOT NULL,
                subnet TEXT UNIQUE NOT NULL, gateway TEXT NOT NULL, dhcp_start TEXT NOT NULL, dhcp_end TEXT NOT NULL,
                bridge TEXT UNIQUE NOT NULL, libvirt_name TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS attachments (vm_id TEXT PRIMARY KEY, network_id TEXT NOT NULL REFERENCES networks(network_id),
                mac TEXT UNIQUE NOT NULL, attached_at TEXT NOT NULL)''')
    @contextmanager
    def _tx(self):
        c=sqlite3.connect(self.db_path,timeout=15,isolation_level=None)
        c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA foreign_keys=ON'); c.execute('BEGIN IMMEDIATE')
            yield c; c.commit()
        except BaseException:
            c.rollback(); raise
        finally: c.close()
    @staticmethod
    def _actor(context) -> str:
        if context.active is not True: raise NetworkError('ACCOUNT_DISABLED','Account inactive')
        return uid(context.actor_id)
    def _get(self,c,network_id,context):
        actor=self._actor(context)
        r=c.execute('SELECT * FROM networks WHERE network_id=?',(uid(network_id),)).fetchone()
        if not r or r['owner_id']!=actor: raise NetworkError('NETWORK_FORBIDDEN','Network unavailable')
        return dict(r)
    @staticmethod
    def _public(n):
        return {**n,'state':'simulated','simulated':True}
    def create_tenant_network(self, context: TrustedContext) -> dict:
        owner=self._actor(context)
        with self._tx() as c:
            old=c.execute('SELECT * FROM networks WHERE owner_id=?',(owner,)).fetchone()
            if old: return self._public(dict(old))
            try: subnet=self.ip.allocate([r[0] for r in c.execute('SELECT subnet FROM networks')])
            except ValueError: raise NetworkError('POOL_EXHAUSTED','No subnet available') from None
            net_id=str(uuid4()); slot=int(subnet.network_address)
            n={'network_id':net_id,'owner_id':owner,**self.ip.addresses(subnet),'bridge':f'c7{slot:08x}',
               'libvirt_name':f'c7-{net_id}','created_at':utc_now()}
            c.execute('INSERT INTO networks VALUES (:network_id,:owner_id,:subnet,:gateway,:dhcp_start,:dhcp_end,:bridge,:libvirt_name,:created_at)',n)
            return self._public(n)
    def validate_network_assignment(self, network_id: str, owner_id: str) -> bool:
        """Internal worker only: owner_id must come from trusted inventory, never browser."""
        with self._tx() as c:
            return c.execute('SELECT 1 FROM networks WHERE network_id=? AND owner_id=?',(uid(network_id),uid(owner_id))).fetchone() is not None
    def attach_vm_network(self, vm_id: str, network_id: str, mac: str, context: TrustedContext, *, trusted_vm_owner: str) -> dict:
        """Internal worker must obtain trusted_vm_owner and MAC from verified VM inventory."""
        actor=self._actor(context); vm=uid(vm_id)
        if uid(trusted_vm_owner)!=actor: raise NetworkError('FORBIDDEN','VM ownership mismatch')
        if not isinstance(mac,str) or not re.fullmatch(r'[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}',mac): raise NetworkError('INVALID_MAC','Invalid MAC')
        mac=mac.lower()
        if int(mac[:2],16)&1 or mac=='00:00:00:00:00:00': raise NetworkError('INVALID_MAC','Invalid unicast MAC')
        with self._tx() as c:
            n=self._get(c,network_id,context)
            r=c.execute('SELECT * FROM attachments WHERE vm_id=?',(vm,)).fetchone()
            if r:
                if r['network_id']!=n['network_id'] or r['mac']!=mac: raise NetworkError('ASSIGNMENT_CONFLICT','VM already assigned')
            else:
                try: c.execute('INSERT INTO attachments VALUES (?,?,?,?)',(vm,n['network_id'],mac,utc_now()))
                except sqlite3.IntegrityError: raise NetworkError('MAC_CONFLICT','MAC already assigned') from None
            return {'vm_id':vm,'network_id':n['network_id'],'mac':mac,'private_ip':None,'simulated':True}
    def get_vm_network(self, vm_id: str, context: TrustedContext) -> dict:
        with self._tx() as c:
            actor=self._actor(context)
            r=c.execute('SELECT a.*,n.subnet,n.owner_id FROM attachments a JOIN networks n USING(network_id) WHERE vm_id=? AND owner_id=?',(uid(vm_id),actor)).fetchone()
            if not r: raise NetworkError('NOT_FOUND','VM network unavailable')
            return {**dict(r),'private_ip':None,'simulated':True}
    def release_vm_network(self, vm_id: str, context: TrustedContext, *, resources_released: bool) -> None:
        """Trusted worker only, after verifying actual domain/NIC release."""
        if resources_released is not True: raise NetworkError('RESOURCE_IN_USE','VM resources not released')
        with self._tx() as c:
            actor=self._actor(context)
            r=c.execute('SELECT a.vm_id FROM attachments a JOIN networks n USING(network_id) WHERE vm_id=? AND owner_id=?',(uid(vm_id),actor)).fetchone()
            if not r: raise NetworkError('NOT_FOUND','VM network unavailable')
            c.execute('DELETE FROM attachments WHERE vm_id=?',(uid(vm_id),))
    def delete_tenant_network(self, network_id: str, context: TrustedContext) -> None:
        with self._tx() as c:
            n=self._get(c,network_id,context)
            if c.execute('SELECT 1 FROM attachments WHERE network_id=?',(n['network_id'],)).fetchone(): raise NetworkError('RESOURCE_IN_USE','VM attachments remain')
            c.execute('DELETE FROM networks WHERE network_id=?',(n['network_id'],))
    def get_network_metrics(self, network_id: str, context: TrustedContext) -> dict:
        with self._tx() as c: return NetworkMonitor.metrics(self._get(c,network_id,context))
    def get_host_network(self, context: TrustedContext) -> dict:
        self._actor(context)
        if 'host.metrics' not in context.permissions: raise NetworkError('FORBIDDEN','Host metrics permission required')
        return NetworkMonitor.host()
    def preview_network_xml(self, network_id: str, context: TrustedContext) -> str:
        with self._tx() as c: return IsolationManager.network_xml(self._get(c,network_id,context))
    def reconcile_networks(self) -> dict:
        """Internal inventory integrity check only; no real Libvirt state available."""
        with self._tx() as c:
            return {'mode':'mock','real_state_verified':False,'network_count':c.execute('SELECT count(*) FROM networks').fetchone()[0],
                    'attachment_count':c.execute('SELECT count(*) FROM attachments').fetchone()[0],
                    'integrity_ok':c.execute('PRAGMA integrity_check').fetchone()[0]=='ok',
                    'foreign_key_ok':not c.execute('PRAGMA foreign_key_check').fetchall(),'timestamp':utc_now()}
