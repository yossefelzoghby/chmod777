import os
import shutil
import unittest

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from virtualization.recovery_manager import RecoveryManager
from virtualization.validators import VMError


@unittest.skipUnless(
    os.getenv("RUN_REAL_VM_TESTS") == "1",
    "Requires explicitly authorized Ubuntu KVM lab",
)
class TestRealRecoveryAcceptance(unittest.TestCase):
    """Fault injection at worker boundaries, using disposable real resources."""

    def setUp(self):
        from virtualization.standalone_real_demo import load_manager

        settings = os.environ.get(
            "VIRTUALIZATION_LAB_SETTINGS"
        )

        self.assertTrue(
            settings,
            "Lab settings required.",
        )

        self.m, self.owner, self.settings = load_manager(
            settings
        )

        self.addCleanup(self.m.hypervisor.close)

        self.recovery = RecoveryManager(self.m)

        self.assertTrue(
            self.m.health_check()["ready_for_real_tests"],
            "Real KVM environment is not ready.",
        )

    def _config(self, **overrides):
        config = dict(self.settings["demo_vm"])

        config.update(
            vm_id=str(uuid4()),
            start=False,
        )

        config.update(overrides)

        self.addCleanup(
            self._cleanup,
            config["vm_id"],
        )

        return config

    def _cleanup(self, vm_id):

        self.recovery.reconcile()

        try:
            vm = self.m.get_vm_details(
                vm_id,
                self.owner,
            )

        except VMError as exc:
            if exc.code == "NOT_FOUND":
                return

            raise

        self.assertFalse(
            vm["recovery_required"],
            f"Manual recovery: {vm_id}",
        )

        if vm["state"] in {
            "running",
            "paused",
            "stopping",
        }:
            self.m.force_stop_vm(
                vm_id,
                self.owner,
            )

        self.m.delete_vm(
            vm_id,
            self.owner,
            retain_disk=False,
        )

    def _expect_pending(self, vm_id):

        vm = self.m.get_vm_details(
            vm_id,
            self.owner,
        )

        self.assertTrue(
            vm["recovery_required"]
        )

    def _reconcile(self, vm_id):

        report = self.recovery.reconcile()

        self.assertIn(
            vm_id,
            report["reconciled"],
            report,
        )

        self.assertFalse(
            self.m.get_vm_details(
                vm_id,
                self.owner,
            )["recovery_required"]
        )

        return self.m.get_vm_details(
            vm_id,
            self.owner,
        )

    def test_interruption_after_real_disk_creation(self):

        config = self._config()

        vm_id = config["vm_id"]

        original = self.m.disks.create_overlay

        def interrupted(*args, **kwargs):
            original(*args, **kwargs)

            raise VMError(
                "LAB_INJECTED",
                "Injected after disk creation.",
            )

        with patch.object(
            self.m.disks,
            "create_overlay",
            side_effect=interrupted,
        ):
            with self.assertRaises(VMError) as raised:
                self.m.create_vm(
                    config,
                    self.owner,
                )

        self.assertEqual(
            raised.exception.code,
            "PROVISIONING_FAILED",
        )

        self._expect_pending(vm_id)

        path = self.m.disks._disk_path(
            self.owner.actor_id,
            vm_id,
        )

        self.assertTrue(path.is_file())

        vm = self._reconcile(vm_id)

        self.assertEqual(
            vm["state"],
            "deleted",
        )

        self.assertTrue(
            vm["disk"]["allocated"]
        )

        self.m.release_storage(
            vm_id,
            self.owner,
        )

        self.assertFalse(path.exists())

    def test_failed_disk_creation_without_artifact(self):

        config = self._config()

        vm_id = config["vm_id"]

        with patch.object(
            self.m.disks,
            "create_overlay",
            side_effect=VMError(
                "LAB_INJECTED",
                "Injected before disk creation.",
            ),
        ):
            with self.assertRaises(VMError):
                self.m.create_vm(
                    config,
                    self.owner,
                )

        self._expect_pending(vm_id)

        vm = self._reconcile(vm_id)

        self.assertEqual(
            vm["state"],
            "deleted",
        )

        self.assertFalse(
            vm["disk"]["allocated"]
        )

    def test_interruption_after_real_domain_registration(self):

        config = self._config()

        vm_id = config["vm_id"]

        original = self.m.hypervisor.create

        def interrupted(*args, **kwargs):
            original(*args, **kwargs)

            raise VMError(
                "LAB_INJECTED",
                "Injected after domain registration.",
            )

        with patch.object(
            self.m.hypervisor,
            "create",
            side_effect=interrupted,
        ):
            with self.assertRaises(VMError) as raised:
                self.m.create_vm(
                    config,
                    self.owner,
                )

        self.assertEqual(
            raised.exception.code,
            "PROVISIONING_FAILED",
        )

        self._expect_pending(vm_id)

        self.assertEqual(
            self.m.hypervisor.get_state(vm_id),
            "stopped",
        )

        vm = self._reconcile(vm_id)

        self.assertEqual(
            vm["state"],
            "stopped",
        )

    def test_failed_start_preserves_real_stopped_domain(self):

        config = self._config()

        vm_id = config["vm_id"]

        self.m.create_vm(
            config,
            self.owner,
        )

        with patch.object(
            self.m.hypervisor,
            "transition",
            side_effect=VMError(
                "LAB_INJECTED",
                "Injected startup failure.",
            ),
        ):
            with self.assertRaises(VMError) as raised:
                self.m.start_vm(
                    vm_id,
                    self.owner,
                )

        self.assertEqual(
            raised.exception.code,
            "OPERATION_FAILED",
        )

        self._expect_pending(vm_id)

        self.assertEqual(
            self.m.hypervisor.get_state(vm_id),
            "stopped",
        )

        self.assertEqual(
            self._reconcile(vm_id)["state"],
            "stopped",
        )

    def test_interruption_after_real_vm_start(self):

        config = self._config()

        vm_id = config["vm_id"]

        self.m.create_vm(
            config,
            self.owner,
        )

        original = self.m.hypervisor.transition

        def interrupted(vm, action, **kwargs):

            result = original(
                vm,
                action,
                **kwargs,
            )

            if action == "start":
                raise VMError(
                    "LAB_INJECTED",
                    "Injected after activation.",
                )

            return result

        with patch.object(
            self.m.hypervisor,
            "transition",
            side_effect=interrupted,
        ):
            with self.assertRaises(VMError):
                self.m.start_vm(
                    vm_id,
                    self.owner,
                )

        self._expect_pending(vm_id)

        self.assertEqual(
            self.m.hypervisor.get_state(vm_id),
            "running",
        )

        vm = self._reconcile(vm_id)

        self.assertEqual(
            vm["state"],
            "running",
        )

        self.m._verify_domain(
            self.m._get_vm(
                vm_id,
                self.owner,
            )
        )

    def test_concurrent_duplicate_real_creation(self):

        config = self._config()

        vm_id = config["vm_id"]

        def create():
            try:
                self.m.create_vm(
                    dict(config),
                    self.owner,
                )

                return "created"

            except VMError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    lambda _: create(),
                    range(2),
                )
            )

        self.assertCountEqual(
            results,
            [
                "created",
                "ALREADY_EXISTS",
            ],
        )

        domains = [
            domain
            for domain in self.m.hypervisor.list_domains()
            if domain.UUIDString() == vm_id
        ]

        self.assertEqual(
            len(domains),
            1,
        )

    def test_storage_release_receipt_and_file_removal(self):

        config = self._config()

        vm = self.m.create_vm(
            config,
            self.owner,
        )

        vm_id = vm["vm_id"]

        path = self.m.disks.get_internal_path(
            vm["disk"],
            self.owner.actor_id,
        )

        blocks = path.stat().st_blocks * 512

        self.assertGreater(blocks, 0)

        retained = self.m.delete_vm(
            vm_id,
            self.owner,
            retain_disk=True,
        )

        self.assertTrue(
            retained["disk"]["allocated"]
        )

        self.assertTrue(path.is_file())

        before = shutil.disk_usage(
            self.settings["storage_root"]
        ).free

        released = self.m.release_storage(
            vm_id,
            self.owner,
        )

        after = shutil.disk_usage(
            self.settings["storage_root"]
        ).free

        self.assertFalse(
            released["disk"]["allocated"]
        )

        self.assertFalse(
            os.path.lexists(path)
        )

        self.assertTrue(
            self.m.disks.confirmed_release(
                vm["disk"],
                self.owner.actor_id,
            )
        )

        print(
            "Storage release evidence:",
            {
                "allocated_blocks_bytes": blocks,
                "free_before_bytes": before,
                "free_after_bytes": after,
            },
            flush=True,
        )

    def _verify_os_profile(self, os_id):

        profile = self.settings[
            "approved_templates"
        ].get(os_id)

        if not profile or not profile.get("approved"):
            self.skipTest(
                "Authorized image for "
                + os_id
                + " not configured."
            )

        config = self._config(
            os_id=os_id,
            name="Lab-" + os_id,
            vcpu=profile["min_vcpu"],
            ram_mib=profile["min_ram_mib"],
            disk_gib=profile["min_disk_gib"],
            ssh=False,
            vnc=profile.get(
                "vnc_supported",
                False,
            ),
        )

        vm = self.m.create_vm(
            config,
            self.owner,
        )

        domain = self.m.hypervisor.get_domain(
            vm["vm_id"]
        )

        self.assertEqual(
            domain.UUIDString(),
            vm["vm_id"],
        )

        self.assertEqual(
            self.m.hypervisor.get_state(
                vm["vm_id"]
            ),
            "stopped",
        )

        self.m._verify_domain(
            self.m._get_vm(
                vm["vm_id"],
                self.owner,
            ),
            profile,
        )

        print(
            "Real domain configuration verified:",
            os_id,
            flush=True,
        )

    def test_freebsd_configuration(self):

        self._verify_os_profile(
            "freebsd"
        )

    def test_windows11_configuration(self):

        self._verify_os_profile(
            "windows-11"
        )


if __name__ == "__main__":
    unittest.main()