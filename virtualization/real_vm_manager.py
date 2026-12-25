import os
import stat
import xml.etree.ElementTree as ET
try:
    import fcntl
except ImportError:
    fcntl = None
import copy
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager, nullcontext
from .validators import VMError, authorize, require_active, validate_uuid, validate_config, validate_name, validate_integer
from .domain_builder import generate_mac
from .event_store import utc_now
from .real_libvirt_connection import RealLibvirtConnection
from .real_disk_manager import RealDiskManager
from .real_domain_builder import build_real_domain_xml
from .real_resource_manager import RealResourceManager
from .real_runtime_tracker import RealRuntimeTracker
from .real_event_store import RealEventStore
from .real_monitor import RealMonitor
from .real_firmware_manager import RealFirmwareManager
from .real_domain_security import resolve_network


class RealVMManager:

    def __init__(self, *, db_path, approved_templates, approved_networks, storage_root, context_provider, network_adapter=None):
        if fcntl is None:
            raise VMError("HOST_UNSUPPORTED", "Real engine requires Linux.")
        if not callable(context_provider):
            raise VMError('INVALID_CONTEXT_PROVIDER', 'Trusted account provider required.')
        self.network_adapter = network_adapter
        self.context_provider = context_provider
        self.storage_root = Path(storage_root)
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock_path = self.db_path.with_suffix('.lock')
        self.hypervisor = RealLibvirtConnection()
        self.hypervisor.connect()
        self.store = RealEventStore(self.db_path)
        self.profiles = copy.deepcopy(approved_templates)
        self.networks = copy.deepcopy(approved_networks)
        self.disks = RealDiskManager(approved_templates=self.profiles, hypervisor=self.hypervisor, storage_root=storage_root)
        self.resources = RealResourceManager(storage_path=storage_root)
        self.firmware = RealFirmwareManager(self.hypervisor, self.disks)
        self.runtime = RealRuntimeTracker()
        self.monitor = RealMonitor(self.hypervisor, storage_root)

    @contextmanager
    def operation_lock(self):
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _refresh_context(self, context):
        actor = require_active(context)
        fresh = self.context_provider(context)
        if require_active(fresh) != actor:
            raise VMError('FORBIDDEN', 'Invalid trusted identity.')
        return fresh

    def _all(self):
        with self.store.transaction() as conn:
            return self.store.list_vms(conn)

    def _get_vm(self, vm_id, context):
        vm_id = validate_uuid(vm_id)
        with self.store.transaction() as conn:
            vm = self.store.get_vm(conn, vm_id)
        if vm is None:
            raise VMError('NOT_FOUND', 'Virtual machine not found.')
        authorize(vm, context)
        return vm

    def _save(self, vm):
        vm['updated_at'] = utc_now()
        with self.store.transaction() as conn:
            self.store.save_vm(conn, vm)

    def _public_vm(self, vm):
        hidden = {'domain_xml', 'network_ref', 'runtime', 'pending_operation', 'retained_firmware'}
        result = {key: copy.deepcopy(value) for key, value in vm.items() if key not in hidden}
        result['usage'] = self.runtime.get_runtime(vm['runtime'])
        result['recovery_required'] = bool(vm.get('pending_operation'))
        return result

    def _profile(self, config):
        profile = self.profiles.get(config['os_id'])
        if not profile or not profile.get('approved'):
            raise VMError('TEMPLATE_NOT_APPROVED', 'Template is not approved.')
        minimums = {'vcpu': 'min_vcpu', 'ram_mib': 'min_ram_mib', 'disk_gib': 'min_disk_gib'}
        for key, minimum in minimums.items():
            if config[key] < profile[minimum]:
                raise VMError('INVALID_PROFILE', f'Insufficient {key}.')
        if config.get('ssh') and (not profile.get('ssh_supported', False)):
            raise VMError('INVALID_PROFILE', 'SSH is unavailable for this template.')
        if config.get('vnc') and (not profile.get('vnc_supported', False)):
            raise VMError('INVALID_PROFILE', 'VNC is unavailable for this template.')
        return profile

    def _network(self, network_id, owner_id):
        name = resolve_network(self.networks, network_id, owner_id)
        try:
            libvirt_network = self.hypervisor._connect().networkLookupByName(name)
            if not libvirt_network.isActive():
                raise VMError("NETWORK_UNAVAILABLE", "Approved network is inactive.")
        except self.hypervisor.libvirt.libvirtError:
            raise VMError("NETWORK_UNAVAILABLE", "Approved network is unavailable.") from None
        return name

    def _approved_domain_xml(self, vm, xml, context):
        adapter = getattr(self, 'network_adapter', None)
        if adapter is None:
            return xml
        from .network_integration import attach_approved_nic
        return attach_approved_nic(adapter, vm, xml, context)

    def _network_admission(self, vm, context):
        adapter = getattr(self, 'network_adapter', None)
        if adapter is None:
            return nullcontext()
        from .network_integration import admission
        return admission(adapter, vm, context)

    def _verify_domain(self, vm, profile=None, require_confinement=True):
        profile = profile or self._profile(vm)
        disk = vm["disk"]
        if (not disk["allocated"] or disk["disk_id"] != vm["vm_id"]
                or disk["owner_id"] != vm["owner_id"]):
            raise VMError("DISK_MISSING", "VM storage identity is unavailable.")
        path = self.disks._verify_file(
            self.disks._disk_path(vm["owner_id"], vm["vm_id"])
        )
        self.hypervisor.verify_configuration(
            vm["vm_id"], path, vm["network_ref"], vm["mac"], vm["vnc"], profile,
        )
        actual = self.hypervisor.get_configuration(vm["vm_id"])
        if actual["vcpu"] != vm["vcpu"] or actual["ram_mib"] != vm["ram_mib"]:
            raise VMError("CONFIG_MISMATCH", "VM resource allocation changed.")
        domain = self.hypervisor.get_domain(vm["vm_id"])
        try:
            if require_confinement and domain.isActive():
                label, enforcing = domain.securityLabel()
                if not label or not enforcing:
                    raise VMError("CONFINEMENT_REQUIRED", "Guest confinement is not enforcing.")
        except self.hypervisor.libvirt.libvirtError:
            raise VMError("CONFINEMENT_UNAVAILABLE", "Guest confinement could not be checked.") from None

    def _confirm_activated(self, vm):
        try:
            self._verify_domain(vm)
            if self.hypervisor.get_state(vm["vm_id"]) != "running":
                raise VMError("STATE_UNCONFIRMED", "Running state was not confirmed.")
        except Exception:
            try:
                if self.hypervisor.get_state(vm["vm_id"]) in {"running", "paused", "stopping"}:
                    self.hypervisor.transition(vm["vm_id"], "force_stop")
            except Exception:
                pass
            raise

    def _verify_offline_disk(self, vm):
        disk = self.disks.inspect_disk(vm["disk"], vm["owner_id"])
        if disk["virtual_size_gib"] != vm["disk_gib"]:
            raise VMError("DISK_SIZE_MISMATCH", "Virtual disk allocation changed.")
        path = self.disks._disk_path(vm["owner_id"], vm["vm_id"])
        self.hypervisor.assert_disk_unused(path, allow_inactive_vm=vm["vm_id"])

    def _require_ready(self, vm):
        if vm.get('pending_operation'):
            raise VMError('RECOVERY_REQUIRED', 'An unfinished operation requires recovery.')

    def _check_capacity(self, config, exclude_vm_id=None, additional_disk_gib=0, starting=False):
        vms = self._all()
        for vm in vms:
            if vm['vm_id'] != exclude_vm_id and vm.get('pending_operation'):
                raise VMError('RECOVERY_REQUIRED', 'Unresolved resources prevent new allocations.')
        self.resources.check_capacity(vms, config, exclude_vm_id=exclude_vm_id, additional_disk_gib=additional_disk_gib, starting=starting)

    def _begin(self, vm, action, requested=None):
        vm['pending_operation'] = {'action': action, 'started_at': utc_now(), 'requested': requested}
        self._save(vm)

    def _finish(self, vm, new_state, event_type, context, uncertain=False):
        candidate = copy.deepcopy(vm)
        previous = candidate['state']
        observed_at = utc_now()
        previous_uncertain = candidate["runtime"]["uncertain_seconds"]
        self.runtime.observe(candidate["runtime"], new_state, observed_at,
                             continuity_confirmed=False)
        usage = self.runtime.get_runtime(candidate["runtime"])
        uncertain = uncertain or candidate["runtime"]["uncertain_seconds"] > previous_uncertain
        candidate['state'] = new_state
        candidate['pending_operation'] = None
        candidate['updated_at'] = observed_at
        with self.store.transaction() as conn:
            self.store.save_vm(conn, candidate)
            self.store.append_event(conn, candidate, event_type, previous, new_state,
                                    context, occurred_at=observed_at, uncertain=uncertain,
                                    reconciliation={"usage": usage})
        vm.clear()
        vm.update(candidate)
        self.monitor.reset_cpu_sample(vm['vm_id'])
        return self._public_vm(vm)

    def _record_failure(self, vm):
        if vm.get('pending_operation'):
            vm['pending_operation']['recovery_required'] = True
        self._save(vm)

    def create_vm(self, config, trusted_context):
        config = validate_config(config)
        with self.operation_lock():
            context = self._refresh_context(trusted_context)
            owner_id = require_active(context)
            profile = self._profile(config)
            network_ref = self._network(config['network_id'], owner_id)
            vm_id = config.get('vm_id', str(uuid4()))
            records = self._all()
            if any((vm['vm_id'] == vm_id for vm in records)):
                raise VMError('ALREADY_EXISTS', 'VM already exists.')
            self._check_capacity(config, additional_disk_gib=config['disk_gib'])
            mac = generate_mac(vm_id)
            if any((vm.get('mac') == mac and vm['state'] != 'deleted' for vm in records)):
                raise VMError('MAC_CONFLICT', 'MAC address conflict.')
            vm = {**config, 'vm_id': vm_id, 'libvirt_uuid': vm_id, 'owner_id': owner_id, 'network_ref': network_ref, 'mac': mac, 'state': 'creating', 'simulated': False, 'created_at': utc_now(), 'runtime': self.runtime.initialize(), 'disk': {'disk_id': vm_id, 'owner_id': owner_id, 'template_id': config['os_id'], 'allocated': False, 'simulated': False}}
            vm.pop('start', None)
            self._begin(vm, 'create')
            try:
                vm['disk'] = self.disks.create_overlay(vm_id, owner_id, config['os_id'], config['disk_gib'])
                with self.store.transaction() as conn:
                    self.store.save_vm(conn, vm)
                    self.store.append_event(conn, vm, 'storage_allocated', 'creating', 'creating', context)
                disk_path = self.disks.get_internal_path(vm['disk'], owner_id)
                vm['domain_xml'] = build_real_domain_xml(vm, disk_path, network_ref, profile)
                vm['domain_xml'] = self._approved_domain_xml(vm, vm['domain_xml'], context)
                self._save(vm)
                state = self.hypervisor.create(vm_id, vm['domain_xml'])
                self._verify_domain(vm, profile)
                self._verify_offline_disk(vm)
                self._finish(vm, state, 'created', context)
            except Exception:
                self._record_failure(vm)
                raise VMError('PROVISIONING_FAILED', 'Creation failed. Recovery is required.') from None
            if config['start']:
                return self._action_locked(vm, 'start', context)
            return self._public_vm(vm)

    def _action_locked(self, vm, action, context):
        context = self._refresh_context(context)
        authorize(vm, context)
        self._require_ready(vm)
        if vm['state'] == 'deleted':
            raise VMError('INVALID_STATE', 'VM is deleted.')
        vm_id = vm['vm_id']
        actual_state = self.hypervisor.get_state(vm_id)
        if actual_state != vm['state']:
            raise VMError('RECONCILIATION_REQUIRED', 'Stored and actual states differ.')
        allowed = {'start': {'stopped'}, 'shutdown': {'running'}, 'restart': {'running'}, 'pause': {'running'}, 'resume': {'paused'}, 'force_stop': {'running', 'paused', 'stopping'}}
        if actual_state not in allowed[action]:
            raise VMError('INVALID_STATE', 'Operation is not allowed.')
        if action == 'force_stop':
            if 'vm.force_stop' not in context.permissions:
                raise VMError('FORBIDDEN', 'Force stop permission required.')
        self._verify_domain(vm, require_confinement=action not in {'shutdown', 'force_stop'})
        if action in {'start', 'restart', 'resume'}:
            self._profile(vm)
            network_ref = self._network(vm['network_id'], vm['owner_id'])
            if network_ref != vm['network_ref']:
                raise VMError('NETWORK_CHANGED', 'Network reconciliation required.')
            if not vm['disk']['allocated']:
                raise VMError('DISK_MISSING', 'VM storage is unavailable.')
            if action == 'start':
                self._verify_offline_disk(vm)
            self._check_capacity(vm, exclude_vm_id=vm_id, starting=action == 'start')
        self._begin(vm, action)
        try:
            if action == 'restart':
                self.hypervisor.transition(vm_id, 'shutdown')
                self._finish(vm, 'stopped', 'stopped', context)
                self._begin(vm, 'restart_start')
                context = self._refresh_context(context)
                authorize(vm, context)
                network_ref = self._network(vm['network_id'], vm['owner_id'])
                if network_ref != vm['network_ref']:
                    raise VMError('NETWORK_CHANGED', 'Network changed.')
                self._verify_domain(vm)
                self._verify_offline_disk(vm)
                self._check_capacity(vm, exclude_vm_id=vm_id, starting=True)
                with self._network_admission(vm, context):
                    state = self.hypervisor.transition(vm_id, 'start')
                    self._confirm_activated(vm)
                return self._finish(vm, state, 'restarted', context)
            if action in {"start", "resume"}:
                with self._network_admission(vm, context):
                    state = self.hypervisor.transition(vm_id, action)
                    self._confirm_activated(vm)
            else:
                state = self.hypervisor.transition(vm_id, action)
            if action == "pause":
                self._verify_domain(vm)
            event_names = {'start': 'started', 'shutdown': 'stopped', 'force_stop': 'force_stopped', 'pause': 'paused', 'resume': 'resumed'}
            return self._finish(vm, state, event_names[action], context)
        except Exception:
            self._record_failure(vm)
            raise VMError('OPERATION_FAILED', 'VM operation failed. Verify actual state.') from None

    def _perform_action(self, vm_id, action, trusted_context):
        with self.operation_lock():
            context = self._refresh_context(trusted_context)
            vm = self._get_vm(vm_id, context)
            return self._action_locked(vm, action, context)

    def start_vm(self, vm_id, trusted_context):
        return self._perform_action(vm_id, 'start', trusted_context)

    def shutdown_vm(self, vm_id, trusted_context):
        return self._perform_action(vm_id, 'shutdown', trusted_context)

    def force_stop_vm(self, vm_id, trusted_context):
        return self._perform_action(vm_id, 'force_stop', trusted_context)

    def restart_vm(self, vm_id, trusted_context):
        return self._perform_action(vm_id, 'restart', trusted_context)

    def pause_vm(self, vm_id, trusted_context):
        return self._perform_action(vm_id, 'pause', trusted_context)

    def resume_vm(self, vm_id, trusted_context):
        return self._perform_action(vm_id, 'resume', trusted_context)

    def delete_vm(self, vm_id, trusted_context, retain_disk=False):
        if type(retain_disk) is not bool:
            raise VMError('INVALID_CONFIG', 'Invalid retention option.')
        with self.operation_lock():
            context = self._refresh_context(trusted_context)
            vm = self._get_vm(vm_id, context)
            self._require_ready(vm)
            if vm['state'] != 'deleted':
                state = self.hypervisor.get_state(vm_id)
                if state != 'stopped':
                    raise VMError('INVALID_STATE', 'Stop VM before deleting it.')
                profile = self.profiles.get(vm['os_id'])
                if not profile:
                    raise VMError("RECOVERY_REQUIRED", "Template metadata unavailable.")
                self._verify_domain(vm, profile)
                self._verify_offline_disk(vm)
                vm["firmware_cleanup_pending"] = bool(
                    profile.get("firmware") == "uefi" or profile.get("tpm")
                )
                if vm["firmware_cleanup_pending"]:
                    vm["retained_firmware"] = self.firmware.capture(vm, profile)
                self._begin(vm, 'delete', {'retain_disk': retain_disk})
                try:
                    self.hypervisor.transition(
                        vm_id, 'delete', retain_firmware=retain_disk
                    )
                    if not retain_disk:
                        vm["firmware_cleanup_pending"] = False
                        vm.pop("retained_firmware", None)
                    self._finish(vm, 'deleted', 'deleted', context)
                except Exception:
                    self._record_failure(vm)
                    raise
            if not retain_disk and vm['disk']['allocated']:
                return self._release_locked(vm, context)
            return self._public_vm(vm)

    def _release_locked(self, vm, context):
        pending = vm.get("pending_operation") or {}
        if pending and pending.get("action") != "release_firmware":
            self._require_ready(vm)
        if vm["state"] != "deleted":
            raise VMError("INVALID_STATE", "Delete VM before releasing storage.")
        if vm.get("firmware_cleanup_pending"):
            self._begin(vm, "release_firmware")
            try:
                self.firmware.release(vm)
                updated = copy.deepcopy(vm)
                updated["firmware_cleanup_pending"] = False
                updated.pop("retained_firmware", None)
                self._finish(updated, "deleted", "firmware_released", context)
                vm.clear()
                vm.update(updated)
            except Exception:
                self._record_failure(vm)
                raise VMError("FIRMWARE_RECOVERY_REQUIRED",
                              "Firmware release requires reconciliation.") from None
        elif pending:
            raise VMError("RECOVERY_REQUIRED", "Firmware metadata inconsistent.")
        if not vm["disk"]["allocated"]:
            return self._public_vm(vm)
        try:
            self.hypervisor.get_domain(vm["vm_id"])
        except VMError as exc:
            if exc.code != "NOT_FOUND":
                raise
        else:
            raise VMError("DOMAIN_EXISTS", "Domain still exists.")
        self._begin(vm, 'release_storage')
        try:
            self.disks.delete_disk(vm['disk'], vm['owner_id'])
            return self._finish(vm, 'deleted', 'storage_released', context)
        except Exception:
            self._record_failure(vm)
            raise

    def release_storage(self, vm_id, trusted_context):
        with self.operation_lock():
            context = self._refresh_context(trusted_context)
            vm = self._get_vm(vm_id, context)
            return self._release_locked(vm, context)

    def get_vm_details(self, vm_id, trusted_context):
        context = self._refresh_context(trusted_context)
        vm = self._get_vm(vm_id, context)
        result = self._public_vm(vm)
        if vm['state'] != 'deleted':
            try:
                result['state'] = self.hypervisor.get_state(vm_id)
            except VMError:
                result['state'] = 'unknown'
        result["reconciliation_required"] = result["state"] != vm["state"]
        if vm["disk"].get("allocated"):
            try:
                if (vm["disk"]["disk_id"] != vm["vm_id"]
                        or vm["disk"]["owner_id"] != vm["owner_id"]):
                    raise VMError("DISK_IDENTITY_MISMATCH", "Disk identity changed.")
                path = self.disks._verify_file(
                    self.disks._disk_path(vm["owner_id"], vm["vm_id"])
                )
                result["disk"]["physical_size_bytes"] = path.stat().st_blocks * 512
                result["disk"]["physical_size_status"] = "observed"
                result["disk"]["physical_size_timestamp"] = utc_now()
            except (VMError, OSError, KeyError):
                result["disk"]["physical_size_bytes"] = None
                result["disk"]["physical_size_status"] = "unavailable"
                result["reconciliation_required"] = True
        return result

    def get_vm_status(self, vm_id, trusted_context):
        vm = self.get_vm_details(vm_id, trusted_context)
        return {'vm_id': vm['vm_id'], 'state': vm['state'], 'simulated': False, 'reconciliation_required': vm['reconciliation_required']}

    def list_vms(self, trusted_context):
        context = self._refresh_context(trusted_context)
        result = []
        for vm in self._all():
            if vm['state'] == 'deleted':
                continue
            try:
                authorize(vm, context)
            except VMError:
                continue
            result.append(self.get_vm_details(vm['vm_id'], context))
        return result

    def update_vm_resources(self, vm_id, config, trusted_context):
        allowed = {'name', 'vcpu', 'ram_mib', 'disk_gib'}
        if not isinstance(config, dict) or not config or set(config) - allowed:
            raise VMError('INVALID_CONFIG', 'Invalid resource update.')
        with self.operation_lock():
            context = self._refresh_context(trusted_context)
            vm = self._get_vm(vm_id, context)
            self._require_ready(vm)
            if self.hypervisor.get_state(vm_id) != 'stopped':
                raise VMError('INVALID_STATE', 'VM must be stopped.')
            self._verify_domain(vm)
            self._verify_offline_disk(vm)
            updated = copy.deepcopy(vm)
            updated.update(config)
            validate_name(updated['name'])
            validate_integer(updated['vcpu'], 1, 64, 'vCPU')
            validate_integer(updated['ram_mib'], 512, 262144, 'RAM')
            validate_integer(updated['disk_gib'], 5, 2048, 'disk')
            if updated['disk_gib'] < vm['disk_gib']:
                raise VMError('DISK_SHRINK_FORBIDDEN', 'Disk shrinking is forbidden.')
            self._profile(updated)
            self._check_capacity(updated, exclude_vm_id=vm_id, additional_disk_gib=updated['disk_gib'] - vm['disk_gib'])
            self._begin(vm, 'resize', config)
            try:
                if updated['disk_gib'] != vm['disk_gib']:
                    self.disks.resize_disk(vm['disk'], vm['owner_id'], updated['disk_gib'])
                    updated['disk'] = vm['disk']
                if updated['vcpu'] != vm['vcpu'] or updated['ram_mib'] != vm['ram_mib']:
                    self.hypervisor.update_hardware(vm_id, updated['vcpu'], updated['ram_mib'])
                updated['pending_operation'] = vm['pending_operation']
                allocation_changed = any((updated[key] != vm[key] for key in ('vcpu', 'ram_mib', 'disk_gib')))
                return self._finish(updated, 'stopped', 'allocation_changed' if allocation_changed else 'configuration_changed', context)
            except Exception:
                self._record_failure(vm)
                raise VMError('RESIZE_FAILED', 'Resource update requires reconciliation.') from None

    def get_vm_metrics(self, vm_id, trusted_context):
        context = self._refresh_context(trusted_context)
        vm = self._get_vm(vm_id, context)
        if vm["state"] == "deleted":
            raise VMError("INVALID_STATE", "VM is deleted.")
        self._verify_domain(vm)
        metrics = self.monitor.get_vm_metrics(vm["vm_id"])
        usage = self.runtime.get_runtime(vm["runtime"])
        metrics["observed_uptime_seconds"] = usage["current_uptime_seconds"]
        last = usage["last_observed_at"]
        fresh = bool(last and self.runtime.elapsed(last, utc_now()) <= 30)
        matching = metrics["state"] == vm["runtime"].get("last_state")
        if metrics["state"] == "stopped":
            metrics["uptime_seconds"] = 0
            metrics["uptime_status"] = "stopped"
        elif fresh and matching and usage["session_since"] and metrics["state"] in {"running", "paused"}:
            metrics["uptime_seconds"] = usage["current_uptime_seconds"]
            metrics["uptime_status"] = "checkpointed"
        else:
            metrics["uptime_seconds"] = None
            metrics["uptime_status"] = "stale_or_unavailable"
        return metrics

    def get_host_metrics(self, trusted_context):
        context = self._refresh_context(trusted_context)
        if 'host.metrics' not in context.permissions:
            raise VMError('FORBIDDEN', 'Host metrics permission required.')
        vms = self._all()
        allocated = self.resources.get_allocated_resources(vms)
        metrics = self.monitor.get_host_metrics(reserved_ram_mib=self.resources.reserved['ram_mib'], reserved_vcpu=self.resources.reserved['vcpu'], allocated_vm_disk_gib=allocated['disk_gib'])
        metrics['capacity'] = self.resources.get_capacity()
        metrics['available'] = self.resources.get_available_resources(vms)
        metrics["low_storage"] = metrics["low_disk_space"] or metrics["available"]["disk_gib"] == 0
        return metrics

    def get_pending_events(self, limit=100):
        return self.store.pending_events(limit)

    def acknowledge_event(self, event_id):
        return self.store.acknowledge_event(validate_uuid(event_id))

    def health_check(self):
        connected = False
        kvm_access = False
        kvm_capable = False
        hypervisor = {"connected": False, "mode": "real"}
        try:
            hypervisor = self.hypervisor.connect()
            connected = hypervisor.get("connected") is True
            if connected:
                capabilities = ET.fromstring(self.hypervisor._connect().getCapabilities())
                kvm_capable = any(node.get("type") == "kvm"
                                  for node in capabilities.findall(".//guest/arch/domain"))
        except Exception:
            pass
        try:
            kvm_access = (stat.S_ISCHR(os.stat("/dev/kvm").st_mode)
                          and os.access("/dev/kvm", os.R_OK | os.W_OK))
        except OSError:
            pass
        ready = connected and kvm_access and kvm_capable
        return {"status": "ready_for_testing" if ready else "not_ready", "mode": "real",
                "hypervisor": hypervisor, "kvm_access": kvm_access,
                "kvm_capable": kvm_capable, "ready_for_real_tests": ready,
                "real_vm_execution": False, "guest_boot_verified": False}