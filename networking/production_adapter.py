"""Candidate lab adapter. The mock allocator is a planning ledger, not production authority.

The authorized host operator must serialize plan edits and lifecycle operations with
this adapter. No HTTP routes, automatic activation, or real-mode guard bypass.
"""
from contextlib import contextmanager
from ipaddress import IPv4Network
from pathlib import Path
import os
import stat
from .network_manager import NetworkManager, NetworkError, uid
from .linux_network_worker import LinuxNetworkWorker, TenantPlan, Reservation, fail
from .network_monitor import utc_now


def candidate_plans(inventory: NetworkManager) -> tuple[TenantPlan, ...]:
    """Materialize durable fixed reservations from the existing planning ledger.

    Only a trusted single lifecycle worker may call this. Existing reservations
    survive repeated calls and process restarts. Attachment release remains an
    explicit trusted operation, after actual domain release has been verified.
    """
    with inventory._tx() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS candidate_reservations (
            vm_id TEXT PRIMARY KEY REFERENCES attachments(vm_id) ON DELETE CASCADE,
            network_id TEXT NOT NULL REFERENCES networks(network_id),
            ip TEXT NOT NULL, UNIQUE(network_id,ip))''')
        plans = []
        for n in c.execute('SELECT * FROM networks ORDER BY network_id').fetchall():
            net = IPv4Network(n['subnet'])
            attachments = c.execute('SELECT * FROM attachments WHERE network_id=? ORDER BY vm_id', (n['network_id'],)).fetchall()
            saved = {r['vm_id']: r['ip'] for r in c.execute('SELECT * FROM candidate_reservations WHERE network_id=?', (n['network_id'],))}
            if set(saved)-{a['vm_id'] for a in attachments}: fail('Reservation inventory mismatch')
            used = set(saved.values())
            addresses = iter(str(net.network_address+i) for i in range(10,255))
            reservations = []
            for a in attachments:
                address = saved.get(a['vm_id'])
                if address is None:
                    address = next((ip for ip in addresses if ip not in used), None)
                    if address is None: fail('Tenant reservation pool exhausted')
                    c.execute('INSERT INTO candidate_reservations VALUES (?,?,?)', (a['vm_id'], n['network_id'], address))
                    used.add(address)
                reservations.append(Reservation(a['vm_id'], a['mac'], address))
            plans.append(TenantPlan(n['network_id'], n['owner_id'], n['subnet'], tuple(reservations)))
        return tuple(plans)


class CandidateNetworkAdapter:
    """Root worker-only API. Approval and actual lifecycle are separate operations.

    A plan change invalidates approval until the operator stages a new policy.
    Never instantiate this from a public request handler.
    """
    def __init__(self, inventory: NetworkManager, worker: LinuxNetworkWorker):
        self.inventory, self.worker = inventory, worker

    @contextmanager
    def locked(self):
        import fcntl  # Linux only, not needed by the portable planning tests
        path = self.worker._manifest_path().parent / 'lifecycle.lock'
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077:
                fail('Untrusted lifecycle lock')
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _owned(self, plans, network_id, context):
        owner = self.inventory._actor(context)
        plan = next((p for p in plans if p.network_id == uid(network_id) and p.owner_id == owner), None)
        if plan is None: raise NetworkError('NETWORK_FORBIDDEN', 'Network unavailable')
        return plan

    def _vm(self, plans, vm_id, context):
        owner = self.inventory._actor(context)
        plan = next((p for p in plans if p.owner_id == owner and any(r.vm_id == uid(vm_id) for r in p.reservations)), None)
        if plan is None: raise NetworkError('NETWORK_FORBIDDEN', 'VM network unavailable')
        return plan

    def _approved(self, plans):
        manifest = self.worker._read_manifest()
        if not isinstance(manifest, dict) or manifest.get('version')!=1 or manifest.get('blocked') or not manifest.get('digest'):
            fail('No active approved policy')
        expected = [self.worker._plan_record(p) for p in plans]
        if manifest.get('plans') != expected or self.worker.rules_digest() != manifest['digest']:
            fail('Planning ledger differs from approved live policy')
        return manifest['digest']

    def stage_policy(self, *, uplink, approved_egress=(), management=()):
        """Explicit operator-only policy staging. Keep the emergency hold active.

        The trusted lifecycle service must already be stopped; no guest start or
        inventory changes may race this transaction. Never clear the hold here.
        """
        with self.locked():
            plans=candidate_plans(self.inventory)
            # Conservative dedicated-host staging: do not change policy while
            # any domain is running, including an unrecognized one.
            if self.worker.virsh('list','--uuid').split(): fail('Stop active domains before policy staging')
            self.worker.apply_emergency_hold()
            return self.worker.apply_policy(plans,uplink=uplink,approved_egress=approved_egress,management=management)

    def create_tenant_network(self, network_id, context):
        with self.locked():
            plans = candidate_plans(self.inventory); p = self._owned(plans, network_id, context)
            digest = self._approved(plans)
            # All reservations must be approved before creating the definition.
            self.worker.create_tenant_network(p, policy_digest=digest)
            return {'network_id':p.network_id,'state':'created','simulated':False}

    def delete_tenant_network(self, network_id, context):
        with self.locked():
            plans = candidate_plans(self.inventory); p = self._owned(plans, network_id, context)
            self._approved(plans)
            if p.reservations: raise NetworkError('RESOURCE_IN_USE','VM reservations remain')
            self.worker.delete_tenant_network(p)
            # If this commit fails, the retained record is safe and reconciliation
            # reports the missing definition. Never release the subnet first.
            self.inventory.delete_tenant_network(p.network_id, context)
            return {'network_id':p.network_id,'state':'deleted','simulated':False}

    def validate_network_assignment(self, network_id, owner_id):
        with self.locked():
            plans = candidate_plans(self.inventory); self._approved(plans)
            return any(p.network_id == uid(network_id) and p.owner_id == uid(owner_id) for p in plans)

    def attach_vm_network(self, vm_id, network_id, context):
        """Return approved NIC XML for the lifecycle worker, not a hot-plug API."""
        with self.locked():
            plans = candidate_plans(self.inventory); p = self._owned(plans, network_id, context)
            self._approved(plans)
            return p.interface_xml(vm_id)

    @contextmanager
    def admit_vm_start(self, vm_id, context):
        """Lifecycle worker executes the approved start inside this lock scope."""
        with self.locked():
            plans = candidate_plans(self.inventory); p = self._vm(plans, vm_id, context)
            digest = self._approved(plans)
            if self.worker.quarantine_present(): fail('Emergency network hold is active or status unavailable')
            self.worker.verify_network_definition(p)
            result = self.worker.assert_start_allowed(p, vm_id, policy_digest=digest)
            self.worker.verify_persistent_nic(p, vm_id)
            yield result

    def assert_start_allowed(self, vm_id, context):
        """Read-only diagnostic; never use this alone to authorize a later start."""
        with self.admit_vm_start(vm_id, context) as result:
            return result

    def get_vm_network(self, vm_id, context):
        with self.locked():
            plans = candidate_plans(self.inventory); p = self._vm(plans, vm_id, context)
            self._approved(plans)
            self.worker.verify_network_definition(p)
            return self.worker.get_verified_lease(p, vm_id)

    def get_network_metrics(self, network_id, context):
        with self.locked():
            plans = candidate_plans(self.inventory); p = self._owned(plans, network_id, context)
            self._approved(plans)
            self.worker.verify_network_definition(p)
            try: return self.worker.get_network_metrics(p)
            except NetworkError:
                return {'network_id':p.network_id,'interface':p.bridge,'interface_status':None,'rx_bytes':None,'tx_bytes':None,'timestamp':utc_now(),'simulated':False,'available':False}

    def get_host_network(self, context):
        self.inventory._actor(context)
        if 'host.metrics' not in context.permissions: raise NetworkError('FORBIDDEN','Host metrics permission required')
        with self.locked(): return self.worker.get_host_network()

    def reconcile_networks(self, *, inventory_loader=None):
        """Trusted operator/supervisor only. Never release a hold automatically.

        A trusted loader can open the existing ledger inside the same lifecycle
        lock. Database/allocator/plan failures must enter emergency recovery, not
        escape before the host policy is blocked. Never interpret failure as an
        empty *approved* inventory.
        """
        with self.locked():
            try:
                inventory = inventory_loader() if inventory_loader is not None else self.inventory
                plans = candidate_plans(inventory)
            except Exception:
                return self.worker.quarantine_inventory_failure()
            try:
                digest = self._approved(plans)
            except Exception:
                digest = None
            try:
                return self.worker.reconcile_and_quarantine(plans, policy_digest=digest)
            except Exception:
                # Unexpected reconciliation error: plans are still available.
                return self.worker.emergency_quarantine(plans, {'reconciliation_failed': True})
