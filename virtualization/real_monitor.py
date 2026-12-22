import time
import threading
import xml.etree.ElementTree as ET

from datetime import datetime, timezone

from .validators import validate_uuid, VMError


class RealMonitor:
    def __init__(self, hypervisor, storage_path):
        import psutil

        self.psutil = psutil
        self.hypervisor = hypervisor
        self.storage_path = storage_path

        self.cpu_samples = {}
        self.lock = threading.RLock()

    def _timestamp(self):
        return datetime.now(
            timezone.utc
        ).isoformat()

    def reset_cpu_sample(self, vm_id):
        with self.lock:
            self.cpu_samples.pop(
                validate_uuid(vm_id),
                None,
            )

    def _get_cpu_usage(
        self,
        vm_id,
        cpu_time,
        vcpu,
    ):
        now = time.monotonic_ns()

        with self.lock:
            previous = self.cpu_samples.get(vm_id)

            self.cpu_samples[vm_id] = (
                now,
                cpu_time,
                vcpu,
            )

        if previous is None:
            return None

        old_time, old_cpu, old_vcpu = previous

        elapsed = now - old_time
        delta = cpu_time - old_cpu

        if (
            elapsed <= 0
            or elapsed > 60 * 10**9
            or delta < 0
            or vcpu <= 0
            or vcpu != old_vcpu
        ):
            return None

        return round(
            min(
                100.0,
                delta / (elapsed * vcpu) * 100,
            ),
            2,
        )

    def _sum_counters(
        self,
        targets,
        read_stats,
        indexes,
    ):
        if not targets:
            return [None] * len(indexes)

        totals = [0] * len(indexes)

        try:
            for target in targets:
                stats = read_stats(target)

                for position, index in enumerate(indexes):
                    value = stats[index]

                    if value < 0:
                        totals[position] = None

                    elif totals[position] is not None:
                        totals[position] += value

        except (
            self.hypervisor.libvirt.libvirtError,
            IndexError,
            TypeError,
        ):
            return [None] * len(indexes)

        return totals

    def get_vm_metrics(self, vm_id):
        vm_id = validate_uuid(vm_id)

        try:
            domain = self.hypervisor.get_domain(
                vm_id
            )

            info = domain.info()

            state = self.hypervisor._state(
                domain
            )

        except self.hypervisor.libvirt.libvirtError:
            self.reset_cpu_sample(vm_id)

            raise VMError(
                "METRICS_UNAVAILABLE",
                "VM metrics unavailable.",
            ) from None

        result = {
            "vm_id": vm_id,
            "timestamp": self._timestamp(),
            "state": state,
            "simulated": False,

            "vcpu_allocated": info[3],
            "ram_allocated_mib": info[1] / 1024,

            "cpu_usage_percent": None,
            "guest_ram_used_mib": None,

            "disk_read_bytes": None,
            "disk_write_bytes": None,

            "disk_read_operations": None,
            "disk_write_operations": None,

            "network_rx_bytes": None,
            "network_tx_bytes": None,

            "uptime_seconds": None,

            "guest_memory_status": "unavailable",
            "cpu_status": "unavailable",
        }

        if state == "running":
            result["cpu_usage_percent"] = (
                self._get_cpu_usage(
                    vm_id,
                    info[4],
                    info[3],
                )
            )

            if result["cpu_usage_percent"] is not None:
                result["cpu_status"] = "observed"

        else:
            self.reset_cpu_sample(vm_id)

        if state not in {"running", "paused"}:
            return result

        try:
            memory = domain.memoryStats()

            available = memory.get("available")
            unused = memory.get("unused")
            updated = memory.get("last_update")

            if (
                updated is not None
                and (
                    updated <= 0
                    or time.time() - updated > 30
                )
            ):
                result["guest_memory_status"] = "stale"

            elif (
                available is not None
                and unused is not None
                and available >= unused >= 0
            ):
                result["guest_ram_used_mib"] = round(
                    (available - unused) / 1024,
                    2,
                )

                result["guest_memory_status"] = (
                    "observed"
                    if updated
                    else "timestamp_unavailable"
                )

        except self.hypervisor.libvirt.libvirtError:
            pass

        try:
            root = ET.fromstring(
                domain.XMLDesc(0)
            )

        except (
            self.hypervisor.libvirt.libvirtError,
            ET.ParseError,
        ):
            return result

        disks = [
            node.get("dev")
            for node in root.findall(
                "./devices/disk[@device='disk']/target"
            )
            if node.get("dev")
        ]

        interfaces = [
            node.get("dev")
            for node in root.findall(
                "./devices/interface/target"
            )
            if node.get("dev")
        ]

        for key, value in zip(
            (
                "disk_read_operations",
                "disk_read_bytes",
                "disk_write_operations",
                "disk_write_bytes",
            ),

            self._sum_counters(
                disks,
                domain.blockStats,
                [0, 1, 2, 3],
            ),
        ):
            result[key] = value

        (
            result["network_rx_bytes"],
            result["network_tx_bytes"],
        ) = self._sum_counters(
            interfaces,
            domain.interfaceStats,
            [0, 4],
        )

        return result

    def get_host_metrics(
        self,
        reserved_ram_mib=4096,
        reserved_vcpu=2,
        allocated_vm_disk_gib=None,
    ):
        p = self.psutil

        memory = p.virtual_memory()

        disk = p.disk_usage(
            self.storage_path
        )

        domains = self.hypervisor.list_domains()

        counts = dict.fromkeys(
            (
                "running",
                "stopped",
                "paused",
                "other",
            ),
            0,
        )

        for domain in domains:
            try:
                state = self.hypervisor._state(
                    domain
                )

                counts[
                    state
                    if state in counts
                    else "other"
                ] += 1

            except self.hypervisor.libvirt.libvirtError:
                counts["other"] += 1

        return {
            "timestamp": self._timestamp(),
            "simulated": False,

            "physical_cpu_cores": p.cpu_count(
                logical=False
            ),

            "logical_cpu_cores": p.cpu_count(
                logical=True
            ),

            "cpu_usage_percent": p.cpu_percent(
                interval=0.2
            ),

            "total_ram_mib": round(
                memory.total / 1024**2,
                2,
            ),

            "available_ram_mib": round(
                memory.available / 1024**2,
                2,
            ),

            "used_ram_mib": round(
                memory.used / 1024**2,
                2,
            ),

            "reserved_ram_mib": reserved_ram_mib,
            "reserved_vcpu": reserved_vcpu,

            "total_disk_gib": round(
                disk.total / 1024**3,
                2,
            ),

            "available_disk_gib": round(
                disk.free / 1024**3,
                2,
            ),

            "used_disk_gib": round(
                disk.used / 1024**3,
                2,
            ),

            "allocated_vm_disk_gib": (
                allocated_vm_disk_gib
            ),

            "host_uptime_seconds": max(
                0,
                int(time.time() - p.boot_time()),
            ),

            "running_vms": counts["running"],
            "stopped_vms": counts["stopped"],
            "paused_vms": counts["paused"],
            "other_vms": counts["other"],

            "total_domains": len(domains),

            "low_disk_space": (
                disk.free < 10 * 1024**3
            ),
        }