import json
import tempfile

from pathlib import Path
from uuid import uuid4
from time import sleep

from .vm_manager import VMManager
from .validators import TrustedContext, VMError


def show(title, data):
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)

    print(json.dumps(data, indent=2))


def main():

    owner_a = str(uuid4())
    owner_b = str(uuid4())

    network_a = str(uuid4())
    network_b = str(uuid4())

    context_a = TrustedContext(
        actor_id=owner_a,
        permissions=frozenset({
            "vm.force_stop",
            "host.metrics",
        }),
    )

    context_b = TrustedContext(
        actor_id=owner_b
    )

    with tempfile.TemporaryDirectory() as directory:

        manager = VMManager(
            db_path=Path(directory) / "demo.db",
            mode="mock",
            approved_networks={
                network_a: owner_a,
                network_b: owner_b,
            },
        )

        show(
            "1. Engine Health Check",
            manager.health_check(),
        )

        config = {
            "name": "Ubuntu-VM",
            "os_id": "ubuntu",
            "vcpu": 2,
            "ram_mib": 4096,
            "disk_gib": 30,
            "network_id": network_a,
            "start": False,
            "ssh": True,
            "vnc": True,
        }

        vm = manager.create_vm(
            config, context_a
        )

        vm_id = vm["vm_id"]

        show("2. Create VM", vm)

        show(
            "3. Start VM",
            manager.start_vm(vm_id, context_a),
        )

        sleep(1)

        show(
            "4. Pause VM",
            manager.pause_vm(vm_id, context_a),
        )

        sleep(1)

        show(
            "5. Resume VM",
            manager.resume_vm(vm_id, context_a),
        )

        show(
            "6. VM Metrics",
            manager.get_vm_metrics(vm_id, context_a),
        )

        show(
            "7. Restart VM",
            manager.restart_vm(vm_id, context_a),
        )

        show(
            "8. Shutdown VM",
            manager.shutdown_vm(vm_id, context_a),
        )

        show(
            "9. Resize VM",
            manager.update_vm_resources(
                vm_id,
                {
                    "vcpu": 4,
                    "ram_mib": 8192,
                    "disk_gib": 40,
                },
                context_a,
            ),
        )

        try:
            manager.start_vm(vm_id, context_b)

        except VMError as error:

            show(
                "10. Cross-Tenant Access Denied",
                {
                    "expected": "FORBIDDEN",
                    "actual": error.code,
                },
            )

        show(
            "11. Host Metrics",
            manager.get_host_metrics(context_a),
        )

        show(
            "12. Delete VM",
            manager.delete_vm(vm_id, context_a),
        )

        show(
            "13. Billing Events",
            manager.get_pending_events(),
        )

        print("\nMock virtualization demo completed.")
        print("No real virtual machines were executed.")


if __name__ == "__main__":
    main()