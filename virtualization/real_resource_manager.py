import stat
from pathlib import Path

import psutil

from .validators import VMError, validate_uuid

GIB = 1024 ** 3
MIB = 1024 ** 2


class RealResourceManager:
    """One dedicated host and one worker inventory/operation lock."""

    def __init__(
        self,
        storage_path,
        reserved_vcpu=2,
        reserved_ram_mib=4096,
        reserved_disk_gib=10,
    ):
        self.storage_path = Path(storage_path).absolute()

        self.reserved = {
            "vcpu": reserved_vcpu,
            "ram_mib": reserved_ram_mib,
            "disk_gib": reserved_disk_gib,
        }

        if any(
            type(value) is not int or value < 0
            for value in self.reserved.values()
        ):
            raise VMError(
                "INVALID_CAPACITY",
                "Invalid host reservations.",
            )

    def get_capacity(self):
        memory = psutil.virtual_memory()
        storage = psutil.disk_usage(self.storage_path)

        return {
            "vcpu": max(
                0,
                (psutil.cpu_count(logical=True) or 0)
                - self.reserved["vcpu"],
            ),
            "ram_mib": max(
                0,
                memory.total // MIB
                - self.reserved["ram_mib"],
            ),
            "disk_gib": max(
                0,
                storage.total // GIB
                - self.reserved["disk_gib"],
            ),
        }

    @staticmethod
    def _reserved_disk(vm):
        try:
            allocated = vm["disk"]["allocated"]

            if type(allocated) is not bool:
                raise ValueError

            size = vm["disk_gib"]

            if type(size) is not int or size <= 0:
                raise ValueError

            return size if (
                vm["state"] != "deleted"
                or allocated
                or vm.get("pending_operation")
            ) else 0

        except (KeyError, TypeError, ValueError):
            raise VMError(
                "RECOVERY_REQUIRED",
                "Invalid resource inventory.",
            ) from None

    def _physical_credit(self, vm):
        """
        Credit observed allocated blocks on this filesystem,
        never cached size.
        """

        if not vm or not vm.get("disk", {}).get("allocated"):
            return 0

        try:
            owner = validate_uuid(vm["owner_id"])
            vm_id = validate_uuid(vm["vm_id"])

            path = (
                self.storage_path
                / "instances"
                / owner
                / vm_id
                / "disk.qcow2"
            )

            if path.resolve(strict=True) != path:
                return 0

            info = path.stat()

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_dev != self.storage_path.stat().st_dev
            ):
                return 0

            return min(
                vm["disk_gib"] * GIB,
                max(0, info.st_blocks * 512),
            )

        except (
            OSError,
            RuntimeError,
            VMError,
            KeyError,
            TypeError,
        ):
            return 0

    def _outstanding(
        self,
        vms,
        exclude_vm_id=None,
    ):
        return sum(
            max(
                0,
                self._reserved_disk(vm) * GIB
                - self._physical_credit(vm),
            )
            for vm in vms
            if vm["vm_id"] != exclude_vm_id
        )

    def get_allocated_resources(
        self,
        vms,
        exclude_vm_id=None,
    ):
        used = dict.fromkeys(
            ("vcpu", "ram_mib", "disk_gib"),
            0,
        )

        seen = set()

        for vm in vms:
            try:
                vm_id = validate_uuid(vm["vm_id"])

                if vm_id in seen:
                    raise ValueError

                seen.add(vm_id)

                if vm_id == exclude_vm_id:
                    continue

                if vm["state"] != "deleted":
                    for key in ("vcpu", "ram_mib"):

                        if (
                            type(vm[key]) is not int
                            or vm[key] <= 0
                        ):
                            raise ValueError

                        used[key] += vm[key]

                used["disk_gib"] += self._reserved_disk(vm)

            except (
                KeyError,
                TypeError,
                ValueError,
                VMError,
            ):
                raise VMError(
                    "RECOVERY_REQUIRED",
                    "Invalid resource inventory.",
                ) from None

        return used

    def get_available_resources(self, vms):
        capacity = self.get_capacity()
        used = self.get_allocated_resources(vms)

        available = {
            key: max(0, capacity[key] - used[key])
            for key in capacity
        }

        free = psutil.disk_usage(self.storage_path).free

        physical = (
            free
            - self.reserved["disk_gib"] * GIB
            - self._outstanding(vms)
        )

        available["disk_gib"] = min(
            available["disk_gib"],
            max(0, physical // GIB),
        )

        return available

    def check_capacity(
        self,
        vms,
        config,
        exclude_vm_id=None,
        additional_disk_gib=0,
        starting=False,
    ):
        capacity = self.get_capacity()

        used = self.get_allocated_resources(
            vms,
            exclude_vm_id,
        )

        for key in capacity:

            if (
                type(config.get(key)) is not int
                or config[key] <= 0
            ):
                raise VMError(
                    "INVALID_CONFIG",
                    "Invalid resource request.",
                )

            if used[key] + config[key] > capacity[key]:
                raise VMError(
                    "INSUFFICIENT_RESOURCES",
                    f"Insufficient {key} capacity.",
                )

        previous = next(
            (
                vm for vm in vms
                if vm["vm_id"] == exclude_vm_id
            ),
            None,
        )

        candidate = max(
            0,
            config["disk_gib"] * GIB
            - self._physical_credit(previous),
        )

        promised = (
            self._outstanding(vms, exclude_vm_id)
            + candidate
        )

        free = psutil.disk_usage(self.storage_path).free

        if free < self.reserved["disk_gib"] * GIB + promised:
            raise VMError(
                "INSUFFICIENT_STORAGE",
                "Insufficient physical storage for reservations.",
            )

        if starting:
            minimum_ram = (
                config["ram_mib"]
                + self.reserved["ram_mib"]
            ) * MIB

            if psutil.virtual_memory().available < minimum_ram:
                raise VMError(
                    "INSUFFICIENT_RAM",
                    "Insufficient available physical RAM.",
                )

        return True

    def storage_alert(self):
        storage = psutil.disk_usage(self.storage_path)

        return {
            "free_bytes": storage.free,
            "total_bytes": storage.total,
            "low_storage": (
                storage.free
                < self.reserved["disk_gib"] * GIB
            ),
        }