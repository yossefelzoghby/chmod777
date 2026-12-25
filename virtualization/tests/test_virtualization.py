import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from virtualization.vm_manager import VMManager
from virtualization.validators import TrustedContext, VMError
from virtualization.libvirt_connection import connect_libvirt


class TestVirtualization(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()

        self.db_path = (
            Path(self.directory.name) / "test.db"
        )

        self.owner_a = str(uuid4())
        self.owner_b = str(uuid4())

        self.network_a = str(uuid4())
        self.network_b = str(uuid4())

        self.context_a = TrustedContext(
            actor_id=self.owner_a,
            permissions=frozenset({
                "vm.force_stop",
                "host.metrics",
            }),
        )

        self.context_b = TrustedContext(
            actor_id=self.owner_b,
        )

        self.networks = {
            self.network_a: self.owner_a,
            self.network_b: self.owner_b,
        }

        self.manager = VMManager(
            db_path=self.db_path,
            mode="mock",
            approved_networks=self.networks,
        )

        self.config = {
            "name": "Test-VM",
            "os_id": "ubuntu",
            "vcpu": 2,
            "ram_mib": 4096,
            "disk_gib": 30,
            "network_id": self.network_a,
            "start": False,
        }

    def tearDown(self):
        self.directory.cleanup()

    def create_vm(self):
        return self.manager.create_vm(
            self.config,
            self.context_a,
        )

    def assert_error(self, code, function, *args):
        with self.assertRaises(VMError) as error:
            function(*args)

        self.assertEqual(error.exception.code, code)

    def test_create_vm(self):
        vm = self.create_vm()

        self.assertEqual(vm["state"], "stopped")
        self.assertEqual(vm["owner_id"], self.owner_a)
        self.assertTrue(vm["simulated"])

    def test_start_vm(self):
        vm = self.create_vm()

        result = self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(result["state"], "running")

    def test_shutdown_vm(self):
        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        result = self.manager.shutdown_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(result["state"], "stopped")

    def test_pause_resume(self):
        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        paused = self.manager.pause_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(paused["state"], "paused")

        resumed = self.manager.resume_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(resumed["state"], "running")

    def test_restart(self):
        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        result = self.manager.restart_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(result["state"], "running")

    def test_force_stop(self):
        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        result = self.manager.force_stop_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(result["state"], "stopped")

    def test_force_stop_without_permission(self):
        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        restricted = TrustedContext(self.owner_a)

        self.assert_error(
            "FORBIDDEN",
            self.manager.force_stop_vm,
            vm["vm_id"],
            restricted,
        )

    def test_delete_vm(self):
        vm = self.create_vm()

        result = self.manager.delete_vm(
            vm["vm_id"], self.context_a
        )

        self.assertEqual(result["state"], "deleted")
        self.assertFalse(result["disk"]["allocated"])

        self.assertEqual(
            self.manager.list_vms(self.context_a),
            [],
        )

    def test_retained_storage(self):
        vm = self.create_vm()

        result = self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
            retain_disk=True,
        )

        self.assertTrue(result["disk"]["allocated"])

        metrics = self.manager.get_host_metrics(
            self.context_a
        )

        self.assertEqual(
            metrics["allocated"]["disk_gib"],
            30,
        )

        result = self.manager.release_storage(
            vm["vm_id"], self.context_a
        )

        self.assertFalse(result["disk"]["allocated"])

    def test_cross_tenant_access(self):
        vm = self.create_vm()

        self.assert_error(
            "FORBIDDEN",
            self.manager.start_vm,
            vm["vm_id"],
            self.context_b,
        )

        self.assert_error(
            "FORBIDDEN",
            self.manager.delete_vm,
            vm["vm_id"],
            self.context_b,
        )

        self.assertEqual(
            self.manager.list_vms(self.context_b),
            [],
        )

    def test_wrong_network(self):
        config = dict(self.config)

        config["network_id"] = self.network_b

        self.assert_error(
            "NETWORK_FORBIDDEN",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_invalid_os(self):
        config = dict(self.config)

        config["os_id"] = "unknown-os"

        self.assert_error(
            "INVALID_OS",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_invalid_cpu(self):
        config = dict(self.config)

        config["vcpu"] = -1

        self.assert_error(
            "INVALID_CONFIG",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_insufficient_resources(self):
        config = dict(self.config)

        config["ram_mib"] = 65536

        self.assert_error(
            "INSUFFICIENT_RESOURCES",
            self.manager.create_vm,
            config,
            self.context_a,
        )

        self.assertEqual(
            self.manager.list_vms(self.context_a),
            [],
        )

    def test_forbidden_host_path(self):
        config = dict(self.config)

        config["host_path"] = "/etc/passwd"

        self.assert_error(
            "INVALID_CONFIG",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_forbidden_owner_override(self):
        config = dict(self.config)

        config["owner_id"] = self.owner_b

        self.assert_error(
            "INVALID_CONFIG",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_invalid_state(self):
        vm = self.create_vm()

        self.assert_error(
            "INVALID_STATE",
            self.manager.pause_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_disabled_account(self):
        context = TrustedContext(
            actor_id=self.owner_a,
            active=False,
        )

        self.assert_error(
            "ACCOUNT_DISABLED",
            self.manager.create_vm,
            self.config,
            context,
        )

    def test_resize_vm(self):
        vm = self.create_vm()

        result = self.manager.update_vm_resources(
            vm["vm_id"],
            {
                "vcpu": 4,
                "ram_mib": 8192,
                "disk_gib": 40,
            },
            self.context_a,
        )

        self.assertEqual(result["vcpu"], 4)
        self.assertEqual(result["ram_mib"], 8192)
        self.assertEqual(result["disk_gib"], 40)

    def test_disk_shrink_denied(self):
        vm = self.create_vm()

        self.manager.update_vm_resources(
            vm["vm_id"],
            {"disk_gib": 40},
            self.context_a,
        )

        self.assert_error(
            "DISK_SHRINK_FORBIDDEN",
            self.manager.update_vm_resources,
            vm["vm_id"],
            {"disk_gib": 30},
            self.context_a,
        )

    def test_billing_events(self):
        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        events = self.manager.get_pending_events()

        types = [
            event["event_type"] for event in events
        ]

        self.assertIn("storage_allocated", types)
        self.assertIn("started", types)

        self.assertTrue(
            all(event["simulated"] for event in events)
        )

        identifiers = [
            event["event_id"] for event in events
        ]

        self.assertEqual(
            len(identifiers),
            len(set(identifiers)),
        )

    def test_event_retry_and_acknowledgment(self):
        self.create_vm()

        first = self.manager.get_pending_events()
        second = self.manager.get_pending_events()

        self.assertEqual(
            first[0]["event_id"],
            second[0]["event_id"],
        )

        self.manager.acknowledge_event(
            first[0]["event_id"]
        )

        self.assertEqual(
            self.manager.get_pending_events(),
            [],
        )

    def test_persistence_after_restart(self):
        vm = self.create_vm()

        new_manager = VMManager(
            db_path=self.db_path,
            mode="mock",
            approved_networks=self.networks,
        )

        result = new_manager.get_vm_details(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(
            result["vm_id"],
            vm["vm_id"],
        )

    def test_windows11_security_profile(self):
        config = dict(self.config)

        config.update({
            "os_id": "windows-11",
            "vcpu": 4,
            "ram_mib": 8192,
            "disk_gib": 80,
        })

        vm = self.manager.create_vm(
            config, self.context_a
        )

        self.assertTrue(vm["tpm"])
        self.assertTrue(vm["secure_boot"])
        self.assertEqual(vm["firmware"], "uefi")

        with self.manager.store.transaction() as conn:

            internal = self.manager.store.get_vm(
                conn, vm["vm_id"]
            )

            xml = ET.fromstring(
                internal["domain_xml"]
            )

            self.assertEqual(
                xml.find("devices/tpm/backend").get("version"),
                "2.0",
            )

            self.assertEqual(
                xml.find("devices/graphics").get("listen"),
                "127.0.0.1",
            )

    def test_mock_monitoring(self):
        vm = self.create_vm()

        metrics = self.manager.get_vm_metrics(
            vm["vm_id"], self.context_a
        )

        self.assertTrue(metrics["simulated"])
        self.assertFalse(metrics["metrics_available"])
        self.assertIsNone(metrics["cpu_usage_percent"])

    def test_create_rollback(self):
        with patch.object(
            self.manager.hypervisor,
            "create",
            side_effect=VMError(
                "CREATE_FAILED",
                "Simulated failure.",
            ),
        ):
            self.assert_error(
                "CREATE_FAILED",
                self.manager.create_vm,
                self.config,
                self.context_a,
            )

        self.assertEqual(
            self.manager.list_vms(self.context_a),
            [],
        )

        self.assertEqual(
            self.manager.get_pending_events(),
            [],
        )

    def test_mock_disabled_in_production(self):
        with patch.dict(
            os.environ,
            {"APP_ENV": "production"},
        ):
            self.assert_error(
                "MOCK_DISABLED",
                connect_libvirt,
                "mock",
            )

    def test_real_engine_not_available(self):
        self.assert_error(
            "REAL_ENGINE_UNAVAILABLE",
            connect_libvirt,
            "real",
        )


if __name__ == "__main__":
    unittest.main()