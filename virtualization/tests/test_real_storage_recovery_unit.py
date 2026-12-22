import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from virtualization.domain_builder import generate_mac
from virtualization.real_domain_builder import build_real_domain_xml
from virtualization.real_disk_manager import RealDiskManager
from virtualization.real_firmware_manager import RealFirmwareManager
from virtualization.real_vm_manager import RealVMManager
from virtualization.real_event_store import RealEventStore
from virtualization.real_runtime_tracker import RealRuntimeTracker
from virtualization.recovery_manager import RecoveryManager
from virtualization.validators import VMError, TrustedContext
from virtualization.tests.test_real_reconciliation_unit import SimulatedLab


class TestStorageRecovery(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name)
        self.owner = str(uuid4())
        self.vm_id = str(uuid4())

        self.disk = {
            "disk_id": self.vm_id,
            "owner_id": self.owner,
            "allocated": True,
            "physical_size_bytes": 4096,
        }

        self.manager = RealDiskManager.__new__(
            RealDiskManager
        )

        self.manager.instances = self.root / "instances"

        self.manager.hypervisor = Mock()
        self.manager.hypervisor.assert_disk_unused = Mock()

        self.path = self.manager._disk_path(
            self.owner,
            self.vm_id,
        )

        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"unit-test-data")

        self.manager._verify_file = lambda path: path
        self.manager._sync_dir = Mock()

        self.manager.inspect_disk = Mock(
            return_value=self.disk,
        )

        self.receipt = None
        self.manager._read_receipt = lambda *_: self.receipt

        self.states = []

        def write_receipt(disk, owner_id, state, inode):
            self.states.append(state)

            self.receipt = {
                "state": state,
                "inode": inode,
            }

        self.manager._write_receipt = write_receipt

    def test_release_is_ordered_and_idempotent(self):
        result = self.manager.delete_disk(
            self.disk,
            self.owner,
        )

        self.assertEqual(
            self.states,
            ["prepared", "confirmed"],
        )

        self.assertFalse(self.path.exists())
        self.assertFalse(result["allocated"])

        self.manager.delete_disk(
            self.disk,
            self.owner,
        )

        self.assertEqual(
            self.states,
            ["prepared", "confirmed"],
        )

    def test_prepared_receipt_is_not_confirmation(self):
        self.path.unlink()

        self.receipt = {
            "state": "prepared",
            "inode": 1,
        }

        self.assertFalse(
            self.manager.confirmed_release(
                self.disk,
                self.owner,
            )
        )

    def test_confirmed_receipt_rejects_recreated_path(self):
        self.receipt = {
            "state": "confirmed",
            "inode": 1,
        }

        with self.assertRaises(VMError):
            self.manager.confirmed_release(
                self.disk,
                self.owner,
            )

    def test_cross_owner_release_denied(self):
        with self.assertRaises(VMError) as denied:
            self.manager.delete_disk(
                self.disk,
                str(uuid4()),
            )

        self.assertEqual(
            denied.exception.code,
            "FORBIDDEN",
        )

        self.assertTrue(self.path.exists())

    def test_recovery_requires_receipt(self):
        folder = self.root / "lab"
        folder.mkdir()

        lab = SimulatedLab(folder)
        lab.actual = None

        lab.disks.confirmed_release = lambda *_: True

        vm = {
            "vm_id": self.vm_id,
            "owner_id": self.owner,
            "state": "deleted",
            "vcpu": 1,
            "ram_mib": 512,
            "disk_gib": 5,
            "disk": self.disk,
            "simulated": False,
            "runtime": lab.runtime.initialize(),
            "pending_operation": {
                "action": "release_storage",
            },
        }

        with lab.store.transaction() as conn:
            lab.store.save_vm(conn, vm)

        recovery = RecoveryManager(lab)

        recovery.reconcile()
        recovery.reconcile()

        record = lab._all()[0]

        self.assertFalse(
            record["disk"]["allocated"]
        )

        self.assertIsNone(
            record["pending_operation"]
        )

        self.assertEqual(
            len(lab.store.pending_events()),
            1,
        )


class TestFirmwareRecovery(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        vm_id = str(uuid4())

        directory = Path(self.tmp.name) / vm_id
        directory.mkdir()

        self.path = directory / "disk.qcow2"
        self.path.touch()

        self.profile = {
            "firmware": "uefi",
            "secure_boot": True,
            "tpm": True,
        }

        self.vm = {
            "vm_id": vm_id,
            "owner_id": str(uuid4()),
            "os_id": "windows-11",
            "vcpu": 2,
            "ram_mib": 4096,
            "vnc": True,
            "mac": generate_mac(vm_id),
            "network_ref": "lab",
            "disk": {
                "allocated": True,
            },
        }

        self.xml = build_real_domain_xml(
            self.vm,
            self.path,
            "lab",
            self.profile,
        )

        self.vm["retained_firmware"] = {
            "xml": self.xml,
            "profile": self.profile,
        }

        self.hypervisor = Mock()

        self.hypervisor.libvirt = SimpleNamespace(
            VIR_DOMAIN_XML_INACTIVE=2,
        )

        self.hypervisor.assert_disk_unused = Mock()

        self.domain = Mock()

        self.domain.isActive.return_value = False
        self.domain.XMLDesc.return_value = self.xml

        self.hypervisor.get_domain.return_value = (
            self.domain
        )

        self.hypervisor.get_state.return_value = (
            "stopped"
        )

        self.hypervisor.get_configuration.return_value = {
            "vcpu": 2,
            "ram_mib": 4096,
        }

        self.hypervisor.transition.return_value = (
            "deleted"
        )

        self.disks = Mock()

        self.disks.get_internal_path.return_value = (
            self.path
        )

        self.firmware = RealFirmwareManager(
            self.hypervisor,
            self.disks,
        )

    def test_existing_inactive_definition_cleanup(self):
        self.firmware.release(self.vm)

        self.hypervisor.transition.assert_called_once_with(
            self.vm["vm_id"],
            "delete",
            retain_firmware=False,
        )

        self.hypervisor.create.assert_not_called()

    def test_active_definition_not_removed(self):
        self.domain.isActive.return_value = True

        with self.assertRaises(VMError):
            self.firmware.release(self.vm)

        self.hypervisor.transition.assert_not_called()

    def test_missing_snapshot_not_removed(self):
        self.vm.pop("retained_firmware")

        with self.assertRaises(VMError):
            self.firmware.release(self.vm)

        self.hypervisor.transition.assert_not_called()

    def test_changed_resources_not_removed(self):
        self.hypervisor.get_configuration.return_value = {
            "vcpu": 8,
            "ram_mib": 4096,
        }

        with self.assertRaises(VMError):
            self.firmware.release(self.vm)

        self.hypervisor.transition.assert_not_called()

    def test_restore_definition_only(self):

        class FakeLibvirtError(Exception):

            def get_error_code(self):
                return 42

        self.hypervisor.libvirt = SimpleNamespace(
            libvirtError=FakeLibvirtError,
            VIR_ERR_NO_DOMAIN=42,
            VIR_DOMAIN_XML_INACTIVE=2,
        )

        self.hypervisor.get_domain.side_effect = [
            VMError("NOT_FOUND", "Absent"),
            self.domain,
        ]

        self.hypervisor._connect().lookupByName.side_effect = (
            FakeLibvirtError()
        )

        self.hypervisor.create.return_value = "stopped"

        self.firmware.release(self.vm)

        self.hypervisor.create.assert_called_once_with(
            self.vm["vm_id"],
            self.xml,
        )

        self.hypervisor.transition.assert_called_once_with(
            self.vm["vm_id"],
            "delete",
            retain_firmware=False,
        )


class TestStateTransaction(unittest.TestCase):

    def test_failed_event_does_not_clear_pending(self):

        with tempfile.TemporaryDirectory() as directory:
            m = RealVMManager.__new__(RealVMManager)

            m.store = RealEventStore(
                Path(directory) / "test.db"
            )

            m.runtime = RealRuntimeTracker()
            m.monitor = Mock()

            owner = str(uuid4())

            vm = {
                "vm_id": str(uuid4()),
                "owner_id": owner,
                "state": "stopped",
                "vcpu": 1,
                "ram_mib": 512,
                "disk_gib": 5,
                "disk": {
                    "allocated": True,
                },
                "simulated": False,
                "runtime": m.runtime.initialize(),
                "pending_operation": {
                    "action": "start",
                },
            }

            with m.store.transaction() as conn:
                m.store.save_vm(conn, vm)

            with patch.object(
                m.store,
                "append_event",
                side_effect=RuntimeError,
            ):
                with self.assertRaises(RuntimeError):
                    m._finish(
                        vm,
                        "running",
                        "started",
                        TrustedContext(actor_id=owner),
                    )

            self.assertEqual(
                vm["state"],
                "stopped",
            )

            self.assertEqual(
                vm["pending_operation"]["action"],
                "start",
            )

            with m.store.transaction() as conn:
                stored = m.store.get_vm(
                    conn,
                    vm["vm_id"],
                )

                self.assertEqual(
                    stored["state"],
                    "stopped",
                )


if __name__ == "__main__":
    unittest.main()