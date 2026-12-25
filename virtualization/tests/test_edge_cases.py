import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path
from uuid import uuid4
from copy import deepcopy
from unittest.mock import patch

from virtualization.vm_manager import VMManager
from virtualization.validators import (
    TrustedContext,
    VMError,
    validate_config,
)
from virtualization.domain_builder import build_domain_xml
from virtualization.libvirt_connection import connect_libvirt
from virtualization.resource_manager import ResourceManager
from virtualization.runtime_tracker import RuntimeTracker


class TestVirtualizationEdgeCases(unittest.TestCase):

    def setUp(self):

        self.directory = tempfile.TemporaryDirectory()

        self.owner = str(uuid4())
        self.network = str(uuid4())

        self.context = TrustedContext(
            actor_id=self.owner,
            permissions=frozenset({
                "vm.force_stop",
                "host.metrics",
            }),
        )

        self.manager = VMManager(
            db_path=Path(self.directory.name) / "edge.db",
            mode="mock",
            approved_networks={
                self.network: self.owner,
            },
        )

        self.config = {
            "name": "Edge-Test-VM",
            "os_id": "ubuntu",
            "vcpu": 2,
            "ram_mib": 4096,
            "disk_gib": 30,
            "network_id": self.network,
            "start": False,
            "ssh": True,
            "vnc": True,
        }

    def tearDown(self):
        self.directory.cleanup()

    def create_vm(self, **changes):

        config = dict(self.config)
        config.update(changes)

        return self.manager.create_vm(
            config,
            self.context,
        )

    def assert_error(self, code, function, *args, **kwargs):

        with self.assertRaises(VMError) as error:

            function(*args, **kwargs)

        self.assertEqual(
            error.exception.code,
            code,
        )

    # ==========================================
    # TEST 1: Invalid hypervisor XML
    # ==========================================

    def test_invalid_domain_xml(self):

        hypervisor = connect_libvirt("mock")

        for invalid_xml in ("", None, 123, []):

            with self.subTest(xml=invalid_xml):

                self.assert_error(
                    "INVALID_DOMAIN",
                    hypervisor.create,
                    invalid_xml,
                )

    # ==========================================
    # TEST 2: Invalid host capacity
    # ==========================================

    def test_invalid_host_capacity(self):

        configurations = [
            {
                "total_vcpu": 2,
                "reserved_vcpu": 2,
            },
            {
                "total_ram_mib": 4096,
                "reserved_ram_mib": 4096,
            },
            {
                "total_disk_gib": 50,
                "reserved_disk_gib": 50,
            },
        ]

        for config in configurations:

            with self.subTest(config=config):

                self.assert_error(
                    "INVALID_CAPACITY",
                    ResourceManager,
                    **config,
                )

    # ==========================================
    # TEST 3: Unchanged runtime state
    # ==========================================

    def test_runtime_same_state_no_change(self):

        tracker = RuntimeTracker()

        runtime = tracker.initialize()

        tracker.transition(
            runtime,
            "stopped",
            "running",
        )

        before = deepcopy(runtime)

        tracker.transition(
            runtime,
            "running",
            "running",
            restart=False,
        )

        self.assertEqual(runtime, before)

    # ==========================================
    # TEST 4: Configuration must be dictionary
    # ==========================================

    def test_invalid_configuration_object(self):

        invalid_configs = [
            None,
            [],
            "invalid",
            123,
            True,
        ]

        for config in invalid_configs:

            with self.subTest(config=config):

                self.assert_error(
                    "INVALID_CONFIG",
                    validate_config,
                    config,
                )

    # ==========================================
    # TEST 5: Invalid OS identifier format
    # ==========================================

    def test_invalid_os_identifier_format(self):

        invalid_os_ids = [
            "",
            "../ubuntu",
            "Ubuntu!",
            "a" * 41,
            None,
            123,
        ]

        for os_id in invalid_os_ids:

            with self.subTest(os_id=os_id):

                config = dict(self.config)
                config["os_id"] = os_id

                self.assert_error(
                    "INVALID_OS",
                    validate_config,
                    config,
                )

    # ==========================================
    # TEST 6: Duplicate generated MAC address
    # ==========================================

    def test_mac_collision_is_denied(self):

        with patch(
            "virtualization.vm_manager.generate_mac",
            return_value="52:54:00:aa:bb:cc",
        ):

            first = self.create_vm(
                name="First-VM"
            )

            self.assert_error(
                "MAC_CONFLICT",
                self.create_vm,
                name="Second-VM",
            )

        vms = self.manager.list_vms(
            self.context
        )

        self.assertEqual(len(vms), 1)

        self.assertEqual(
            vms[0]["vm_id"],
            first["vm_id"],
        )

        self.assertEqual(
            len(self.manager.get_pending_events()),
            1,
        )

    # ==========================================
    # TEST 7: Missing disk prevents VM start
    # ==========================================

    def test_missing_disk_prevents_start(self):

        vm = self.create_vm()

        vm_id = vm["vm_id"]

        # Controlled internal fault injection.
        # No real disk files are modified.

        with self.manager.store.transaction() as conn:

            internal = self.manager.store.get_vm(
                conn,
                vm_id,
            )

            internal["disk"]["allocated"] = False

            self.manager.store.save_vm(
                conn,
                internal,
            )

        self.assert_error(
            "DISK_MISSING",
            self.manager.start_vm,
            vm_id,
            self.context,
        )

        result = self.manager.get_vm_status(
            vm_id,
            self.context,
        )

        self.assertEqual(
            result["state"],
            "stopped",
        )

        self.assertEqual(
            len(self.manager.get_pending_events()),
            1,
        )

    # ==========================================
    # TEST 8: Invalid disk retention option
    # ==========================================

    def test_invalid_disk_retention_option(self):

        vm = self.create_vm()

        for invalid_value in ("true", 1, None, []):

            with self.subTest(value=invalid_value):

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.delete_vm,
                    vm["vm_id"],
                    self.context,
                    retain_disk=invalid_value,
                )

        result = self.manager.get_vm_details(
            vm["vm_id"],
            self.context,
        )

        self.assertEqual(
            result["state"],
            "stopped",
        )

        self.assertTrue(
            result["disk"]["allocated"]
        )

    # ==========================================
    # TEST 9: Invalid update object
    # ==========================================

    def test_invalid_update_configuration(self):

        vm = self.create_vm()

        for invalid_config in (None, [], 123, "invalid"):

            with self.subTest(config=invalid_config):

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.update_vm_resources,
                    vm["vm_id"],
                    invalid_config,
                    self.context,
                )

    # ==========================================
    # TEST 10: Empty resource update
    # ==========================================

    def test_empty_update_configuration(self):

        vm = self.create_vm()

        self.assert_error(
            "INVALID_CONFIG",
            self.manager.update_vm_resources,
            vm["vm_id"],
            {},
            self.context,
        )

    # ==========================================
    # TEST 11: UEFI without secure boot
    # ==========================================

    def test_uefi_without_secure_boot_xml(self):

        vm = self.create_vm()

        with self.manager.store.transaction() as conn:

            internal = self.manager.store.get_vm(
                conn,
                vm["vm_id"],
            )

        # Test XML generator directly.
        # This does not change the approved OS profile.

        internal["firmware"] = "uefi"
        internal["secure_boot"] = False
        internal["tpm"] = False

        xml = ET.fromstring(
            build_domain_xml(internal)
        )

        self.assertEqual(
            xml.find("os").get("firmware"),
            "efi",
        )

        features = {
            feature.get("name"): feature.get("enabled")
            for feature in xml.findall(
                "os/firmware/feature"
            )
        }

        self.assertEqual(
            features.get("secure-boot"),
            "no",
        )

        self.assertNotIn(
            "enrolled-keys",
            features,
        )

        self.assertIsNone(
            xml.find("devices/tpm")
        )

    # ==========================================
    # TEST 12: Rename without allocation change
    # ==========================================

    def test_rename_preserves_vm_identity(self):

        vm = self.create_vm()

        result = self.manager.update_vm_resources(
            vm["vm_id"],
            {"name": "Renamed-VM"},
            self.context,
        )

        self.assertEqual(
            result["name"],
            "Renamed-VM",
        )

        for key in (
            "vm_id",
            "owner_id",
            "mac",
            "vcpu",
            "ram_mib",
            "disk_gib",
        ):

            self.assertEqual(
                result[key],
                vm[key],
            )

        events = self.manager.get_pending_events()

        self.assertEqual(
            events[-1]["event_type"],
            "configuration_changed",
        )

    # ==========================================
    # TEST 13: Deleted VM with retained disk
    # ==========================================

    def test_deleted_vm_with_retained_disk_cannot_start(self):

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context,
            retain_disk=True,
        )

        self.assert_error(
            "INVALID_STATE",
            self.manager.start_vm,
            vm["vm_id"],
            self.context,
        )

    # ==========================================
    # TEST 14: Acknowledgment is retry-safe
    # ==========================================

    def test_repeated_event_acknowledgment(self):

        self.create_vm()

        event = self.manager.get_pending_events()[0]

        self.manager.acknowledge_event(
            event["event_id"]
        )

        self.manager.acknowledge_event(
            event["event_id"]
        )

        self.assertEqual(
            self.manager.get_pending_events(),
            [],
        )

    # ==========================================
    # TEST 15: Resource configuration unchanged
    # ==========================================

    def test_noop_resource_update(self):

        vm = self.create_vm()

        result = self.manager.update_vm_resources(
            vm["vm_id"],
            {
                "vcpu": vm["vcpu"],
                "ram_mib": vm["ram_mib"],
                "disk_gib": vm["disk_gib"],
            },
            self.context,
        )

        self.assertEqual(
            result["vcpu"],
            vm["vcpu"],
        )

        self.assertEqual(
            result["ram_mib"],
            vm["ram_mib"],
        )

        self.assertEqual(
            result["disk_gib"],
            vm["disk_gib"],
        )

        events = self.manager.get_pending_events()

        self.assertEqual(
            events[-1]["event_type"],
            "configuration_changed",
        )


if __name__ == "__main__":
    unittest.main()