from uuid import uuid4

from .validators import (
    VMError,
    authorize,
    require_active,
    validate_config,
    validate_uuid,
    validate_name,
    validate_integer,
)

from .libvirt_connection import connect_libvirt
from .domain_builder import build_domain_xml, generate_mac
from .disk_manager import DiskManager
from .resource_manager import ResourceManager
from .runtime_tracker import RuntimeTracker
from .vm_monitor import VMMonitor
from .event_store import EventStore, utc_now


# Development profiles only.
# vCPU, RAM MiB, Disk GiB.

MOCK_OS_PROFILES = {
    "freebsd": (2, 2048, 20),
    "arch-linux": (2, 2048, 20),
    "ubuntu": (2, 4096, 30),
    "linux-mint": (2, 4096, 30),
    "fedora": (2, 4096, 30),
    "debian": (2, 2048, 20),
    "bedrock-linux": (2, 4096, 30),
    "centos-stream": (2, 2048, 25),
    "rocky-linux": (2, 2048, 25),
    "windows-10": (4, 6144, 64),
    "windows-11": (4, 8192, 80),
    "windows-server-2022-desktop": (4, 8192, 80),
    "windows-server-2022-core": (2, 4096, 40),
}


class VMManager:

    def __init__(
        self,
        db_path="storage/virtualization.db",
        *,
        mode,
        approved_networks,
        resource_manager=None,
    ):
        self.hypervisor = connect_libvirt(mode)
        self.store = EventStore(db_path)
        self.disks = DiskManager()

        self.resources = (
            resource_manager or ResourceManager()
        )

        self.runtime = RuntimeTracker()
        self.monitor = VMMonitor(self.runtime)

        self.approved_networks = {
            validate_uuid(network_id): validate_uuid(owner_id)
            for network_id, owner_id in approved_networks.items()
        }

    def _get_vm(self, conn, vm_id, context):
        require_active(context)

        vm_id = validate_uuid(vm_id)
        vm = self.store.get_vm(conn, vm_id)

        if vm is None:
            raise VMError("NOT_FOUND", "VM not found.")

        authorize(vm, context)

        return vm

    def _check_network(self, network_id, owner_id):
        if self.approved_networks.get(network_id) != owner_id:
            raise VMError(
                "NETWORK_FORBIDDEN",
                "Network is not approved for this owner.",
            )

    def _check_profile(self, config):
        profile = MOCK_OS_PROFILES.get(config["os_id"])

        if profile is None:
            raise VMError(
                "INVALID_OS",
                "Unknown OS template.",
            )

        keys = ("vcpu", "ram_mib", "disk_gib")

        for key, minimum in zip(keys, profile):
            if config[key] < minimum:
                raise VMError(
                    "INVALID_PROFILE",
                    f"{key} is below the mock OS requirement.",
                )

    def _public_vm(self, vm):
        hidden = {
            "domain_xml",
            "network_ref",
        }

        result = {
            key: value
            for key, value in vm.items()
            if key not in hidden
        }

        result["usage"] = self.runtime.get_runtime(
            vm["runtime"]
        )

        return result

    def create_vm(self, config, trusted_context):

        owner_id = require_active(trusted_context)

        config = validate_config(config)

        self._check_profile(config)

        self._check_network(
            config["network_id"],
            owner_id,
        )

        vm_id = config.get("vm_id", str(uuid4()))

        is_windows11 = config["os_id"] == "windows-11"

        with self.store.transaction() as conn:

            if self.store.get_vm(conn, vm_id):
                raise VMError(
                    "ALREADY_EXISTS",
                    "VM identifier already exists.",
                )

            all_vms = self.store.list_vms(conn)

            self.resources.check_capacity(
                all_vms,
                config,
            )

            disk = self.disks.create_overlay(
                vm_id,
                owner_id,
                config["os_id"],
                config["disk_gib"],
            )

            mac = generate_mac(vm_id)

            if any(
                vm["mac"] == mac
                and vm["state"] != "deleted"
                for vm in all_vms
            ):
                raise VMError(
                    "MAC_CONFLICT",
                    "Generated network identity conflicts.",
                )

            vm = {
                "vm_id": vm_id,
                "libvirt_uuid": vm_id,
                "owner_id": owner_id,
                "name": config["name"],
                "os_id": config["os_id"],
                "vcpu": config["vcpu"],
                "ram_mib": config["ram_mib"],
                "disk_gib": config["disk_gib"],
                "network_id": config["network_id"],
                "network_ref": (
                    f"tenant-{config['network_id']}"
                ),
                "mac": mac,
                "ssh": config["ssh"],
                "vnc": config["vnc"],
                "firmware": (
                    "uefi" if is_windows11 else "bios"
                ),
                "secure_boot": is_windows11,
                "tpm": is_windows11,
                "disk": disk,
                "runtime": self.runtime.initialize(),
                "state": "creating",
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "simulated": True,
            }

            vm["domain_xml"] = build_domain_xml(vm)

            vm["state"] = self.hypervisor.create(
                vm["domain_xml"]
            )

            self.store.append_event(
                conn,
                vm,
                "storage_allocated",
                "creating",
                "stopped",
                trusted_context,
            )

            if config["start"]:

                previous = vm["state"]

                vm["state"] = self.hypervisor.transition(
                    previous,
                    "start",
                )

                self.runtime.transition(
                    vm["runtime"],
                    previous,
                    vm["state"],
                )

                self.store.append_event(
                    conn,
                    vm,
                    "started",
                    previous,
                    vm["state"],
                    trusted_context,
                )

            self.store.save_vm(conn, vm)

            return self._public_vm(vm)

    def _perform_action(self, vm_id, action, context):

        with self.store.transaction() as conn:

            vm = self._get_vm(
                conn,
                vm_id,
                context,
            )

            previous = vm["state"]

            # Validate the VM state before checking dependencies.
            if previous == "deleted":
                raise VMError(
                    "INVALID_STATE",
                    "Operations on deleted VMs are not allowed.",
                )

            if action in {"start", "restart", "resume"}:

                self._check_network(
                    vm["network_id"],
                    vm["owner_id"],
                )

                if not vm["disk"]["allocated"]:
                    raise VMError(
                        "DISK_MISSING",
                        "VM storage is unavailable.",
                    )

                self.resources.check_capacity(
                    self.store.list_vms(conn),
                    vm,
                    exclude_vm_id=vm["vm_id"],
                )

            if action == "force_stop":

                if "vm.force_stop" not in context.permissions:
                    raise VMError(
                        "FORBIDDEN",
                        "Force stop permission is required.",
                    )

            new_state = self.hypervisor.transition(
                previous,
                action,
            )

            self.runtime.transition(
                vm["runtime"],
                previous,
                new_state,
                restart=(action == "restart"),
            )

            vm["state"] = new_state
            vm["updated_at"] = utc_now()

            event_names = {
                "start": "started",
                "shutdown": "stopped",
                "force_stop": "force_stopped",
                "restart": "restarted",
                "pause": "paused",
                "resume": "resumed",
            }

            self.store.save_vm(conn, vm)

            self.store.append_event(
                conn,
                vm,
                event_names[action],
                previous,
                new_state,
                context,
            )

            return self._public_vm(vm)
    def start_vm(self, vm_id, trusted_context):
        return self._perform_action(
            vm_id, "start", trusted_context
        )

    def shutdown_vm(self, vm_id, trusted_context):
        return self._perform_action(
            vm_id, "shutdown", trusted_context
        )

    def force_stop_vm(self, vm_id, trusted_context):
        return self._perform_action(
            vm_id, "force_stop", trusted_context
        )

    def restart_vm(self, vm_id, trusted_context):
        return self._perform_action(
            vm_id, "restart", trusted_context
        )

    def pause_vm(self, vm_id, trusted_context):
        return self._perform_action(
            vm_id, "pause", trusted_context
        )

    def resume_vm(self, vm_id, trusted_context):
        return self._perform_action(
            vm_id, "resume", trusted_context
        )

    def delete_vm(
        self,
        vm_id,
        trusted_context,
        retain_disk=False,
    ):

        if type(retain_disk) is not bool:
            raise VMError(
                "INVALID_CONFIG",
                "Invalid disk retention option.",
            )

        with self.store.transaction() as conn:

            vm = self._get_vm(
                conn, vm_id, trusted_context
            )

            if vm["state"] == "deleted":
                return self._public_vm(vm)

            previous = vm["state"]

            vm["state"] = self.hypervisor.transition(
                previous, "delete"
            )

            self.store.append_event(
                conn,
                vm,
                "deleted",
                previous,
                "deleted",
                trusted_context,
            )

            if not retain_disk:

                self.disks.delete_disk(
                    vm["disk"],
                    vm["owner_id"],
                )

                self.store.append_event(
                    conn,
                    vm,
                    "storage_released",
                    "deleted",
                    "deleted",
                    trusted_context,
                )

            vm["updated_at"] = utc_now()

            self.store.save_vm(conn, vm)

            return self._public_vm(vm)

    def release_storage(self, vm_id, trusted_context):

        with self.store.transaction() as conn:

            vm = self._get_vm(
                conn, vm_id, trusted_context
            )

            if vm["state"] != "deleted":
                raise VMError(
                    "INVALID_STATE",
                    "VM must be deleted before storage release.",
                )

            if vm["disk"]["allocated"]:

                self.disks.delete_disk(
                    vm["disk"],
                    vm["owner_id"],
                )

                vm["updated_at"] = utc_now()

                self.store.save_vm(conn, vm)

                self.store.append_event(
                    conn,
                    vm,
                    "storage_released",
                    "deleted",
                    "deleted",
                    trusted_context,
                )

            return self._public_vm(vm)

    def list_vms(self, trusted_context):

        actor = require_active(trusted_context)

        allow_all = (
            "resource.manage_all" in trusted_context.permissions
            and trusted_context.audit_reason.strip()
        )

        with self.store.transaction() as conn:

            vms = self.store.list_vms(conn)

            return [
                self._public_vm(vm)
                for vm in vms
                if vm["state"] != "deleted"
                and (
                    vm["owner_id"] == actor
                    or allow_all
                )
            ]

    def get_vm_details(self, vm_id, trusted_context):

        with self.store.transaction() as conn:

            vm = self._get_vm(
                conn, vm_id, trusted_context
            )

            return self._public_vm(vm)

    def get_vm_status(self, vm_id, trusted_context):

        vm = self.get_vm_details(
            vm_id, trusted_context
        )

        return {
            "vm_id": vm["vm_id"],
            "state": vm["state"],
            "simulated": True,
        }

    def update_vm_resources(
        self,
        vm_id,
        config,
        trusted_context,
    ):

        allowed = {
            "name",
            "vcpu",
            "ram_mib",
            "disk_gib",
        }

        if not isinstance(config, dict):
            raise VMError(
                "INVALID_CONFIG",
                "Invalid update configuration.",
            )

        if not config or set(config) - allowed:
            raise VMError(
                "INVALID_CONFIG",
                "Unsupported update fields.",
            )

        with self.store.transaction() as conn:

            vm = self._get_vm(
                conn, vm_id, trusted_context
            )

            if vm["state"] != "stopped":
                raise VMError(
                    "INVALID_STATE",
                    "VM must be stopped before editing.",
                )

            updated = dict(vm)
            updated["disk"] = dict(vm["disk"])

            updated.update(config)

            updated["name"] = validate_name(
                updated["name"]
            )

            validate_integer(
                updated["vcpu"], 1, 64, "vCPU"
            )

            validate_integer(
                updated["ram_mib"], 512, 262144, "RAM"
            )

            validate_integer(
                updated["disk_gib"], 5, 2048, "disk"
            )

            self._check_profile(updated)

            self.resources.check_capacity(
                self.store.list_vms(conn),
                updated,
                exclude_vm_id=vm["vm_id"],
            )

            self.disks.resize_disk(
                updated["disk"],
                updated["owner_id"],
                updated["disk_gib"],
            )

            updated["domain_xml"] = build_domain_xml(
                updated
            )

            updated["updated_at"] = utc_now()

            allocation_changed = any(
                updated[key] != vm[key]
                for key in (
                    "vcpu",
                    "ram_mib",
                    "disk_gib",
                )
            )

            self.store.save_vm(conn, updated)

            self.store.append_event(
                conn,
                updated,
                (
                    "allocation_changed"
                    if allocation_changed
                    else "configuration_changed"
                ),
                "stopped",
                "stopped",
                trusted_context,
            )

            return self._public_vm(updated)

    def get_vm_metrics(self, vm_id, trusted_context):

        with self.store.transaction() as conn:

            vm = self._get_vm(
                conn, vm_id, trusted_context
            )

            return self.monitor.get_vm_metrics(vm)

    def get_host_metrics(self, trusted_context):

        require_active(trusted_context)

        if "host.metrics" not in trusted_context.permissions:
            raise VMError(
                "FORBIDDEN",
                "Host metrics permission is required.",
            )

        with self.store.transaction() as conn:

            return self.resources.get_host_metrics(
                self.store.list_vms(conn)
            )

    def get_pending_events(self, limit=100):

        return self.store.pending_events(limit)

    def acknowledge_event(self, event_id):

        return self.store.acknowledge_event(
            validate_uuid(event_id)
        )

    def health_check(self):

        return {
            "status": "healthy",
            "mode": "mock",
            "hypervisor": self.hypervisor.connect(),
            "real_vm_execution": False,
        }