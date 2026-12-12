from .validators import VMError


class ResourceManager:

    def __init__(
        self,
        total_vcpu=16,
        total_ram_mib=32768,
        total_disk_gib=500,
        reserved_vcpu=2,
        reserved_ram_mib=4096,
        reserved_disk_gib=50,
    ):
        self.capacity = {
            "vcpu": total_vcpu - reserved_vcpu,
            "ram_mib": total_ram_mib - reserved_ram_mib,
            "disk_gib": total_disk_gib - reserved_disk_gib,
        }

        if any(value <= 0 for value in self.capacity.values()):
            raise VMError(
                "INVALID_CAPACITY",
                "Invalid host capacity.",
            )

    def get_allocated_resources(self, vms, exclude_vm_id=None):
        used = {
            "vcpu": 0,
            "ram_mib": 0,
            "disk_gib": 0,
        }

        for vm in vms:
            if vm["vm_id"] == exclude_vm_id:
                continue

            if vm["state"] != "deleted":
                used["vcpu"] += vm["vcpu"]
                used["ram_mib"] += vm["ram_mib"]

            if vm["disk"]["allocated"]:
                used["disk_gib"] += vm["disk_gib"]

        return used

    def check_capacity(self, vms, config, exclude_vm_id=None):
        used = self.get_allocated_resources(
            vms, exclude_vm_id
        )

        for resource in ("vcpu", "ram_mib", "disk_gib"):
            if used[resource] + config[resource] > self.capacity[resource]:
                raise VMError(
                    "INSUFFICIENT_RESOURCES",
                    f"Insufficient {resource} capacity.",
                )

        return True

    def get_available_resources(self, vms):
        used = self.get_allocated_resources(vms)

        return {
            resource: self.capacity[resource] - used[resource]
            for resource in self.capacity
        }

    def get_host_metrics(self, vms):
        return {
            "simulated": True,
            "capacity": dict(self.capacity),
            "allocated": self.get_allocated_resources(vms),
            "available": self.get_available_resources(vms),
            "running_vms": sum(
                vm["state"] == "running" for vm in vms
            ),
            "paused_vms": sum(
                vm["state"] == "paused" for vm in vms
            ),
            "stopped_vms": sum(
                vm["state"] == "stopped" for vm in vms
            ),
            "actual_cpu_usage_percent": None,
            "actual_ram_usage_mib": None,
            "actual_disk_free_bytes": None,
            "actual_host_uptime_seconds": None,
        }