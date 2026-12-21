import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from virtualization.domain_builder import generate_mac
from virtualization.real_domain_builder import build_real_domain_xml
from virtualization.real_domain_security import (
    parse_domain, check_attachment, check_firmware, resolve_network,
)
from virtualization.real_event_store import RealEventStore
from virtualization.real_resource_manager import RealResourceManager, GIB
from virtualization.real_runtime_tracker import RealRuntimeTracker
from virtualization.real_vm_manager import RealVMManager
from virtualization.recovery_manager import RecoveryManager
from virtualization.tests.test_real_reconciliation_unit import SimulatedLab
from virtualization.validators import TrustedContext, VMError


class TestReservations(unittest.TestCase):
    @patch("virtualization.real_resource_manager.psutil.cpu_count", return_value=16)
    @patch("virtualization.real_resource_manager.psutil.virtual_memory",
           return_value=SimpleNamespace(total=16 * GIB, available=12 * GIB))
    @patch("virtualization.real_resource_manager.psutil.disk_usage",
           return_value=SimpleNamespace(total=120 * GIB, free=65 * GIB))
    def test_cumulative_sparse_disk_reservation(self, *_):
        manager = RealResourceManager("/synthetic")
        config = {"vcpu": 2, "ram_mib": 2048, "disk_gib": 40}
        self.assertTrue(manager.check_capacity([], config, additional_disk_gib=40))
        vm = {**config, "vm_id": str(uuid4()), "owner_id": str(uuid4()),
              "state": "stopped", "disk": {"allocated": True}}
        with self.assertRaises(VMError) as error:
            manager.check_capacity([vm], config, additional_disk_gib=40)
        self.assertEqual(error.exception.code, "INSUFFICIENT_STORAGE")
        self.assertEqual(manager.get_available_resources([vm])["disk_gib"], 15)
        self.assertTrue(manager.check_capacity([vm], config, exclude_vm_id=vm["vm_id"], starting=True))
        vm["state"] = "deleted"
        with self.assertRaises(VMError):
            manager.check_capacity([vm], config)

    @patch("virtualization.real_resource_manager.psutil.cpu_count", return_value=16)
    @patch("virtualization.real_resource_manager.psutil.virtual_memory",
           return_value=SimpleNamespace(total=16 * GIB, available=12 * GIB))
    @patch("virtualization.real_resource_manager.psutil.disk_usage",
           return_value=SimpleNamespace(total=120 * GIB, free=45 * GIB))
    def test_existing_physical_allocation_credited_once(self, *_):
        manager = RealResourceManager("/synthetic")
        config = {"vcpu": 2, "ram_mib": 2048, "disk_gib": 40}
        vm = {**config, "vm_id": str(uuid4()), "owner_id": str(uuid4()),
              "state": "stopped", "disk": {"allocated": True}}
        with patch.object(manager, "_physical_credit", side_effect=lambda v: 20 * GIB if v else 0):
            self.assertTrue(manager.check_capacity([vm], config, exclude_vm_id=vm["vm_id"], starting=True))
            self.assertEqual(manager.get_available_resources([vm])["disk_gib"], 15)


class TestDomainHardening(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.vm_id, self.owner = str(uuid4()), str(uuid4())
        self.path = self.root / "instances" / self.owner / self.vm_id / "disk.qcow2"
        self.path.parent.mkdir(parents=True)
        self.path.touch()
        self.base = self.root / "templates" / "ubuntu.qcow2"
        self.base.parent.mkdir()
        self.base.touch()
        self.vm = {"vm_id": self.vm_id, "os_id": "ubuntu", "vnc": True,
                   "vcpu": 2, "ram_mib": 2048, "mac": generate_mac(self.vm_id)}
        self.profile = {"firmware": "bios", "filename": self.base.name,
                        "disk_bus": "virtio", "network_model": "virtio"}
        self.xml = build_real_domain_xml(self.vm, self.path, "lab-a", self.profile)

    def _validate(self, root):
        root = parse_domain(ET.tostring(root, encoding="unicode"), self.vm_id)
        check_attachment(root, self.vm_id, self.path, "lab-a", self.vm["mac"], True)
        check_firmware(root, self.profile)

    def test_approved_backing_reference(self):
        root = ET.fromstring(self.xml)
        self.assertEqual(root.find("./devices/memballoon/stats").get("period"), "10")
        backing = ET.SubElement(root.find("./devices/disk"), "backingStore", {"type": "file"})
        ET.SubElement(backing, "format", {"type": "qcow2"})
        ET.SubElement(backing, "source", {"file": str(self.base)})
        ET.SubElement(backing, "backingStore")
        self._validate(root)

    def test_wrong_backing_reference_rejected(self):
        root = ET.fromstring(self.xml)
        backing = ET.SubElement(root.find("./devices/disk"), "backingStore", {"type": "file"})
        ET.SubElement(backing, "format", {"type": "qcow2"})
        ET.SubElement(backing, "source", {"file": str(self.root / "unexpected.qcow2")})
        with self.assertRaises(VMError):
            self._validate(root)

    def test_wrong_nic_and_readonly_disk_rejected(self):
        root = ET.fromstring(self.xml)
        root.find("./devices/interface/model").set("type", "e1000")
        with self.assertRaises(VMError):
            self._validate(root)
        root = ET.fromstring(self.xml)
        ET.SubElement(root.find("./devices/disk"), "readonly")
        with self.assertRaises(VMError):
            self._validate(root)

    def test_same_network_cannot_belong_to_two_tenants(self):
        a, b, net_a, net_b = [str(uuid4()) for _ in range(4)]
        catalog = {
            net_a: {"owner_id": a, "libvirt_name": "lab", "approved": True},
            net_b: {"owner_id": b, "libvirt_name": "lab", "approved": True},
        }
        for net, owner in ((net_a, a), (net_b, b)):
            with self.assertRaises(VMError) as error:
                resolve_network(catalog, net, owner)
            self.assertEqual(error.exception.code, "NETWORK_CONFLICT")
        catalog[net_b]["libvirt_name"] = "lab-b"
        self.assertEqual(resolve_network(catalog, net_a, a), "lab")


class TestWorkerRecovery(unittest.TestCase):
    def test_health_does_not_claim_execution_when_disconnected(self):
        m = RealVMManager.__new__(RealVMManager)
        m.hypervisor = Mock()
        m.hypervisor.connect.return_value = {"connected": False}
        health = m.health_check()
        self.assertEqual(health["status"], "not_ready")
        self.assertFalse(health["ready_for_real_tests"])
        self.assertFalse(health["real_vm_execution"])

    def test_failed_activation_verification_stops_disposable_guest(self):
        m = RealVMManager.__new__(RealVMManager)
        m.hypervisor = Mock()
        m.hypervisor.get_state.return_value = "running"
        m._verify_domain = Mock(side_effect=VMError("CONFINEMENT_REQUIRED", "Not enforcing"))
        vm_id = str(uuid4())
        with self.assertRaises(VMError):
            m._confirm_activated({"vm_id": vm_id})
        m.hypervisor.transition.assert_called_once_with(vm_id, "force_stop")

    def test_unexpected_disk_size_denied(self):
        m = RealVMManager.__new__(RealVMManager)
        m.disks = Mock()
        m.hypervisor = Mock()
        m.disks.inspect_disk.return_value = {"virtual_size_gib": 6}
        m.hypervisor.assert_disk_unused = Mock()
        vm = {"vm_id": str(uuid4()), "owner_id": str(uuid4()),
              "disk_gib": 5, "disk": {"allocated": True}}
        with self.assertRaises(VMError) as error:
            m._verify_offline_disk(vm)
        self.assertEqual(error.exception.code, "DISK_SIZE_MISMATCH")
        m.hypervisor.assert_disk_unused.assert_not_called()

    def test_runtime_uncertainty_persisted_in_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = RealVMManager.__new__(RealVMManager)
            m.store = RealEventStore(Path(tmp) / "test.db")
            m.runtime = RealRuntimeTracker()
            m.monitor = Mock()
            vm = {"vm_id": str(uuid4()), "owner_id": str(uuid4()),
                  "state": "running", "simulated": False,
                  "vcpu": 2, "ram_mib": 2048, "disk_gib": 5,
                  "disk": {"allocated": True}, "runtime": m.runtime.initialize()}
            m.runtime.observe(vm["runtime"], "running", "2026-01-01T00:00:00+00:00")
            with patch("virtualization.real_vm_manager.utc_now", return_value="2026-01-01T00:00:10+00:00"):
                m._finish(vm, "paused", "paused", TrustedContext(actor_id=vm["owner_id"]))
            event = m.store.pending_events()[0]
            self.assertTrue(event["uncertain"])
            self.assertEqual(event["reconciliation"]["usage"]["uncertain_seconds"], 10)

    def test_corrupt_record_does_not_abort_other_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = SimulatedLab(Path(tmp))
            broken = {"vm_id": str(uuid4()), "owner_id": str(uuid4()),
                      "state": "stopped", "simulated": False}
            valid = {"vm_id": str(uuid4()), "owner_id": str(uuid4()),
                     "state": "stopped", "simulated": False,
                     "vcpu": 1, "ram_mib": 512, "disk_gib": 5,
                     "disk": {"allocated": False}, "runtime": m.runtime.initialize()}
            with m.store.transaction() as conn:
                m.store.save_vm(conn, broken)
                m.store.save_vm(conn, valid)
            m.actual = "running"
            recovery = RecoveryManager(m)
            recovery.record_observation({"vm_id": broken["vm_id"],
                                         "observed_at": "2026-01-01T00:00:00+00:00",
                                         "state": "running"})
            report = recovery.reconcile()
            self.assertIn(valid["vm_id"], report["reconciled"])
            self.assertEqual(report["quarantined_observations"], 1)
            self.assertTrue(any(isinstance(e, dict) and e.get("code") == "METADATA_RECOVERY_REQUIRED"
                                for e in report["errors"]))
            self.assertEqual(recovery.reconcile()["quarantined_observations"], 1)


if __name__ == "__main__":
    unittest.main()