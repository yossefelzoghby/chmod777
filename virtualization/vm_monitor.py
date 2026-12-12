from .event_store import utc_now


class VMMonitor:

    def __init__(self, runtime_tracker):
        self.runtime_tracker = runtime_tracker

    def get_vm_metrics(self, vm):
        return {
            "vm_id": vm["vm_id"],
            "state": vm["state"],
            "timestamp": utc_now(),
            "simulated": True,
            "vcpu_allocated": vm["vcpu"],
            "ram_allocated_mib": vm["ram_mib"],
            "disk_allocated_gib": (
                vm["disk_gib"]
                if vm["disk"]["allocated"]
                else 0
            ),
            "cpu_usage_percent": None,
            "guest_ram_used_mib": None,
            "disk_read_bytes": None,
            "disk_write_bytes": None,
            "network_rx_bytes": None,
            "network_tx_bytes": None,
            "metrics_available": False,
            "runtime": self.runtime_tracker.get_runtime(
                vm["runtime"]
            ),
        }