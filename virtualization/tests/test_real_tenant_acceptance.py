import json
import os
import unittest

from pathlib import Path
from uuid import uuid4

from virtualization.validators import (
    VMError,
    TrustedContext,
    validate_uuid,
)


@unittest.skipUnless(
    os.getenv("RUN_REAL_VM_TESTS") == "1",
    "Requires explicitly authorized Ubuntu KVM lab",
)
class TestRealTenantAcceptance(unittest.TestCase):

    def test_two_distinct_tenants(self):
        from virtualization.real_vm_manager import RealVMManager

        path = os.getenv(
            "VIRTUALIZATION_LAB_SETTINGS"
        )

        self.assertTrue(
            path,
            "Lab settings required",
        )

        settings = json.loads(
            Path(path).read_text(encoding="utf-8")
        )

        owner_a = validate_uuid(
            settings["lab_owner_id"]
        )

        owner_b = validate_uuid(
            settings["lab_owner_b_id"]
        )

        self.assertNotEqual(
            owner_a,
            owner_b,
        )

        identities = {
            owner: TrustedContext(
                actor_id=owner,
                active=True,
                permissions=frozenset({
                    "vm.force_stop",
                }),
            )

            for owner in (
                owner_a,
                owner_b,
            )
        }

        def provider(context):
            identity = identities.get(
                context.actor_id
            )

            if identity is None:
                raise VMError(
                    "FORBIDDEN",
                    "Unknown lab identity.",
                )

            return identity

        manager = RealVMManager(
            db_path=settings["db_path"],
            approved_templates=settings["approved_templates"],
            approved_networks=settings["approved_networks"],
            storage_root=settings["storage_root"],
            context_provider=provider,
        )

        self.addCleanup(
            manager.hypervisor.close
        )

        a = identities[owner_a]
        b = identities[owner_b]

        config_a = dict(
            settings["demo_vm"],
            vm_id=str(uuid4()),
            start=False,
        )

        config_b = dict(
            settings["demo_vm_b"],
            vm_id=str(uuid4()),
            start=False,
        )

        self.assertNotEqual(
            config_a["network_id"],
            config_b["network_id"],
        )

        self.assertNotEqual(
            settings["approved_networks"][
                config_a["network_id"]
            ]["libvirt_name"],

            settings["approved_networks"][
                config_b["network_id"]
            ]["libvirt_name"],
        )

        def cleanup(vm_id, context):
            details = manager.get_vm_details(
                vm_id,
                context,
            )

            if details["state"] in {
                "running",
                "paused",
                "stopping",
            }:
                manager.force_stop_vm(
                    vm_id,
                    context,
                )

            manager.delete_vm(
                vm_id,
                context,
                retain_disk=False,
            )

        vm_a = manager.create_vm(
            config_a,
            a,
        )

        id_a = vm_a["vm_id"]

        self.addCleanup(
            cleanup,
            id_a,
            a,
        )

        vm_b = manager.create_vm(
            config_b,
            b,
        )

        id_b = vm_b["vm_id"]

        self.addCleanup(
            cleanup,
            id_b,
            b,
        )

        for target, intruder in (
            (id_a, b),
            (id_b, a),
        ):
            for method in (
                manager.get_vm_details,
                manager.get_vm_status,
                manager.get_vm_metrics,
                manager.start_vm,
                manager.shutdown_vm,
                manager.force_stop_vm,
                manager.restart_vm,
                manager.pause_vm,
                manager.resume_vm,
                manager.delete_vm,
                manager.release_storage,
            ):
                with self.subTest(
                    target=target,
                    method=method.__name__,
                ):
                    with self.assertRaises(VMError) as denied:
                        method(
                            target,
                            intruder,
                        )

                    self.assertEqual(
                        denied.exception.code,
                        "FORBIDDEN",
                    )

            with self.assertRaises(VMError) as denied:
                manager.update_vm_resources(
                    target,
                    {"vcpu": 2},
                    intruder,
                )

            self.assertEqual(
                denied.exception.code,
                "FORBIDDEN",
            )

        with self.assertRaises(VMError) as denied:
            manager.create_vm(
                dict(
                    config_a,
                    vm_id=str(uuid4()),
                    network_id=config_b["network_id"],
                ),
                a,
            )

        self.assertEqual(
            denied.exception.code,
            "NETWORK_FORBIDDEN",
        )

        disk_a = manager._get_vm(
            id_a,
            a,
        )["disk"]

        with self.assertRaises(VMError):
            manager.disks.inspect_disk(
                disk_a,
                owner_b,
            )

        manager.start_vm(
            id_a,
            a,
        )

        manager.start_vm(
            id_b,
            b,
        )

        self.assertEqual(
            manager.get_vm_status(id_a, a)["state"],
            "running",
        )

        self.assertEqual(
            manager.get_vm_status(id_b, b)["state"],
            "running",
        )

        for vm_id, context in (
            (id_a, a),
            (id_b, b),
        ):
            vm = manager._get_vm(
                vm_id,
                context,
            )

            manager._verify_domain(vm)

        # Hypervisor-running status does not prove guest OS boot.
        # Guest boot, traffic isolation and SSH/VNC connectivity
        # require additional real lab verification.