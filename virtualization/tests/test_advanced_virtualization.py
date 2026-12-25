import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from virtualization.vm_manager import VMManager
from virtualization.validators import TrustedContext, VMError
from virtualization.disk_manager import DiskManager
from virtualization.resource_manager import ResourceManager
from virtualization.runtime_tracker import RuntimeTracker
from virtualization.libvirt_connection import connect_libvirt


class TestAdvancedVirtualization(unittest.TestCase):

    def setUp(self):

        self.directory = tempfile.TemporaryDirectory()

        self.db_path = Path(self.directory.name) / "advanced.db"

        self.owner_a = str(uuid4())
        self.owner_b = str(uuid4())
        self.admin_id = str(uuid4())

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
            actor_id=self.owner_b
        )

        self.admin = TrustedContext(
            actor_id=self.admin_id,
            permissions=frozenset({
                "resource.manage_all",
                "vm.force_stop",
                "host.metrics",
            }),
            audit_reason="Authorized maintenance test",
        )

        self.networks = {
            self.network_a: self.owner_a,
            self.network_b: self.owner_b,
        }

        self.manager = self.new_manager()

        self.config = {
            "name": "Advanced-Test-VM",
            "os_id": "ubuntu",
            "vcpu": 2,
            "ram_mib": 4096,
            "disk_gib": 30,
            "network_id": self.network_a,
            "start": False,
            "ssh": True,
            "vnc": True,
        }

    def tearDown(self):
        self.directory.cleanup()

    def new_manager(self, resources=None, networks=None):

        return VMManager(
            db_path=self.db_path,
            mode="mock",
            approved_networks=(
                self.networks if networks is None else networks
            ),
            resource_manager=resources,
        )

    def create_vm(self, **changes):

        config = dict(self.config)
        config.update(changes)

        return self.manager.create_vm(
            config,
            self.context_a,
        )

    def assert_error(self, code, function, *args, **kwargs):

        with self.assertRaises(VMError) as error:
            function(*args, **kwargs)

        self.assertEqual(error.exception.code, code)

    def get_internal_vm(self, vm_id):

        with self.manager.store.transaction() as conn:

            return self.manager.store.get_vm(
                conn,
                vm_id,
            )

    # ==========================================
    # SECTION 1: OPERATING SYSTEM PROFILES
    # ==========================================

    def test_all_13_os_profiles(self):

        profiles = {
            "freebsd": (2, 2048, 20),
            "arch-linux": (2, 2048, 20),
            "ubuntu": (2, 4096, 30),
            "linux-mint": (2, 4096, 30),
            "fedora": (2, 4096, 30),
            "debian": (2, 2048, 20),
            "bedrock-linux": (2, 4096, 30),
            "centos-stream": (2, 2048, 25),
            "rocky-linux": (2, 2048, 25),
            "windows-10": (4, 6144, 64),
            "windows-11": (4, 8192, 80),
            "windows-server-2022-desktop": (4, 8192, 80),
            "windows-server-2022-core": (2, 4096, 40),
        }

        for os_id, profile in profiles.items():

            with self.subTest(os_id=os_id):

                cpu, ram, disk = profile

                vm = self.create_vm(
                    os_id=os_id,
                    vcpu=cpu,
                    ram_mib=ram,
                    disk_gib=disk,
                )

                vm_id = vm["vm_id"]

                self.assertEqual(vm["os_id"], os_id)
                self.assertEqual(vm["vcpu"], cpu)
                self.assertEqual(vm["ram_mib"], ram)
                self.assertEqual(vm["disk_gib"], disk)
                self.assertEqual(vm["state"], "stopped")
                self.assertTrue(vm["simulated"])

                started = self.manager.start_vm(
                    vm_id, self.context_a
                )

                self.assertEqual(
                    started["state"], "running"
                )

                self.manager.pause_vm(
                    vm_id, self.context_a
                )

                self.manager.resume_vm(
                    vm_id, self.context_a
                )

                self.manager.restart_vm(
                    vm_id, self.context_a
                )

                self.manager.shutdown_vm(
                    vm_id, self.context_a
                )

                deleted = self.manager.delete_vm(
                    vm_id, self.context_a
                )

                self.assertEqual(
                    deleted["state"], "deleted"
                )

                self.assertFalse(
                    deleted["disk"]["allocated"]
                )

    def test_os_minimum_resources(self):

        invalid_profiles = [
            {"vcpu": 1},
            {"ram_mib": 2048},
            {"disk_gib": 20},
            {
                "os_id": "windows-11",
                "vcpu": 2,
                "ram_mib": 4096,
                "disk_gib": 30,
            },
        ]

        for changes in invalid_profiles:

            with self.subTest(changes=changes):

                config = dict(self.config)
                config.update(changes)

                self.assert_error(
                    "INVALID_PROFILE",
                    self.manager.create_vm,
                    config,
                    self.context_a,
                )

    def test_create_and_auto_start(self):

        vm = self.create_vm(start=True)

        self.assertEqual(vm["state"], "running")

        self.assertIsNotNone(
            vm["runtime"]["running_since"]
        )

        events = self.manager.get_pending_events()

        self.assertEqual(
            [event["event_type"] for event in events],
            ["storage_allocated", "started"],
        )

    # ==========================================
    # SECTION 2: MULTIPLE VIRTUAL MACHINES
    # ==========================================

    def test_multiple_vm_creation(self):

        vm1 = self.create_vm(name="VM-1")
        vm2 = self.create_vm(name="VM-2")
        vm3 = self.create_vm(name="VM-3")

        vms = self.manager.list_vms(
            self.context_a
        )

        self.assertEqual(len(vms), 3)

        self.assertEqual(
            len({
                vm1["vm_id"],
                vm2["vm_id"],
                vm3["vm_id"],
            }),
            3,
        )

    def test_unique_mac_addresses(self):

        vm1 = self.create_vm(name="VM-1")
        vm2 = self.create_vm(name="VM-2")

        self.assertNotEqual(
            vm1["mac"],
            vm2["mac"],
        )

        self.assertTrue(
            vm1["mac"].startswith("52:54:00:")
        )

    def test_unique_disk_identity(self):

        vm1 = self.create_vm(name="VM-1")
        vm2 = self.create_vm(name="VM-2")

        self.assertNotEqual(
            vm1["disk"]["disk_id"],
            vm2["disk"]["disk_id"],
        )

    def test_independent_vm_states(self):

        vm1 = self.create_vm(name="VM-1")
        vm2 = self.create_vm(name="VM-2")

        self.manager.start_vm(
            vm1["vm_id"], self.context_a
        )

        state1 = self.manager.get_vm_status(
            vm1["vm_id"], self.context_a
        )

        state2 = self.manager.get_vm_status(
            vm2["vm_id"], self.context_a
        )

        self.assertEqual(state1["state"], "running")
        self.assertEqual(state2["state"], "stopped")

    def test_duplicate_vm_id_denied(self):

        vm_id = str(uuid4())

        self.create_vm(vm_id=vm_id)

        config = dict(self.config)
        config["vm_id"] = vm_id

        self.assert_error(
            "ALREADY_EXISTS",
            self.manager.create_vm,
            config,
            self.context_a,
        )

        self.assertEqual(
            len(self.manager.list_vms(self.context_a)),
            1,
        )

    # ==========================================
    # SECTION 3: CONCURRENT OPERATIONS
    # ==========================================

    def test_concurrent_creation_with_capacity(self):

        barrier = Barrier(4)

        def create_worker(index):

            barrier.wait(timeout=10)

            config = dict(self.config)
            config["name"] = f"Concurrent-VM-{index}"

            return self.manager.create_vm(
                config,
                self.context_a,
            )

        with ThreadPoolExecutor(max_workers=4) as executor:

            results = list(
                executor.map(create_worker, range(4))
            )

        self.assertEqual(len(results), 4)

        self.assertEqual(
            len({vm["vm_id"] for vm in results}),
            4,
        )

        self.assertEqual(
            len(self.manager.list_vms(self.context_a)),
            4,
        )

    def test_concurrent_resource_overallocation(self):

        resources = ResourceManager(
            total_vcpu=4,
            reserved_vcpu=2,
            total_ram_mib=8192,
            reserved_ram_mib=4096,
            total_disk_gib=100,
            reserved_disk_gib=50,
        )

        self.manager = self.new_manager(
            resources=resources
        )

        barrier = Barrier(2)

        def create_worker(index):

            barrier.wait(timeout=10)

            config = dict(self.config)
            config["name"] = f"Capacity-VM-{index}"

            try:

                self.manager.create_vm(
                    config,
                    self.context_a,
                )

                return "SUCCESS"

            except VMError as error:

                return error.code

        with ThreadPoolExecutor(max_workers=2) as executor:

            results = list(
                executor.map(create_worker, range(2))
            )

        self.assertCountEqual(
            results,
            [
                "SUCCESS",
                "INSUFFICIENT_RESOURCES",
            ],
        )

        self.assertEqual(
            len(self.manager.list_vms(self.context_a)),
            1,
        )

        metrics = self.manager.get_host_metrics(
            self.context_a
        )

        self.assertEqual(
            metrics["available"]["vcpu"],
            0,
        )

    def test_concurrent_start_same_vm(self):

        vm = self.create_vm()

        barrier = Barrier(2)

        def start_worker(index):

            barrier.wait(timeout=10)

            try:

                self.manager.start_vm(
                    vm["vm_id"],
                    self.context_a,
                )

                return "SUCCESS"

            except VMError as error:

                return error.code

        with ThreadPoolExecutor(max_workers=2) as executor:

            results = list(
                executor.map(start_worker, range(2))
            )

        self.assertCountEqual(
            results,
            [
                "SUCCESS",
                "INVALID_STATE",
            ],
        )

        events = self.manager.get_pending_events()

        started = [
            event for event in events
            if event["event_type"] == "started"
        ]

        self.assertEqual(len(started), 1)

    # ==========================================
    # SECTION 4: RESOURCE MANAGEMENT
    # ==========================================

    def test_cpu_capacity_limit(self):

        config = dict(self.config)
        config["vcpu"] = 15

        self.assert_error(
            "INSUFFICIENT_RESOURCES",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_ram_capacity_limit(self):

        config = dict(self.config)
        config["ram_mib"] = 32768

        self.assert_error(
            "INSUFFICIENT_RESOURCES",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_storage_capacity_limit(self):

        config = dict(self.config)
        config["disk_gib"] = 451

        self.assert_error(
            "INSUFFICIENT_RESOURCES",
            self.manager.create_vm,
            config,
            self.context_a,
        )

    def test_resource_release_after_delete(self):

        initial = self.manager.get_host_metrics(
            self.context_a
        )

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
        )

        final = self.manager.get_host_metrics(
            self.context_a
        )

        self.assertEqual(
            initial["available"],
            final["available"],
        )

    def test_resize_beyond_capacity_denied(self):

        vm = self.create_vm()

        self.assert_error(
            "INSUFFICIENT_RESOURCES",
            self.manager.update_vm_resources,
            vm["vm_id"],
            {"ram_mib": 65536},
            self.context_a,
        )

        unchanged = self.manager.get_vm_details(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(
            unchanged["ram_mib"],
            4096,
        )

    def test_running_vm_resize_denied(self):

        vm = self.create_vm(start=True)

        self.assert_error(
            "INVALID_STATE",
            self.manager.update_vm_resources,
            vm["vm_id"],
            {"vcpu": 4},
            self.context_a,
        )

    def test_capacity_rechecked_on_start(self):

        vm = self.create_vm()

        reduced_resources = ResourceManager(
            total_vcpu=2,
            reserved_vcpu=1,
        )

        manager = self.new_manager(
            resources=reduced_resources
        )

        self.assert_error(
            "INSUFFICIENT_RESOURCES",
            manager.start_vm,
            vm["vm_id"],
            self.context_a,
        )

    # ==========================================
    # SECTION 5: ADMIN AUTHORIZATION
    # ==========================================

    def test_admin_can_view_owned_resources(self):

        vm = self.create_vm()

        result = self.manager.get_vm_details(
            vm["vm_id"],
            self.admin,
        )

        self.assertEqual(
            result["owner_id"],
            self.owner_a,
        )

    def test_admin_can_manage_vm(self):

        vm = self.create_vm()

        result = self.manager.start_vm(
            vm["vm_id"],
            self.admin,
        )

        self.assertEqual(result["state"], "running")

    def test_admin_without_audit_reason_denied(self):

        vm = self.create_vm()

        unauthorized_admin = TrustedContext(
            actor_id=self.admin_id,
            permissions=frozenset({
                "resource.manage_all",
            }),
        )

        self.assert_error(
            "FORBIDDEN",
            self.manager.start_vm,
            vm["vm_id"],
            unauthorized_admin,
        )

    def test_admin_audit_event_recorded(self):

        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"],
            self.admin,
        )

        events = self.manager.get_pending_events()

        event = events[-1]

        self.assertEqual(
            event["actor_id"],
            self.admin_id,
        )

        self.assertEqual(
            event["owner_id"],
            self.owner_a,
        )

        self.assertEqual(
            event["audit_reason"],
            "Authorized maintenance test",
        )

    def test_admin_can_list_all_tenants(self):

        self.create_vm()

        config = dict(self.config)
        config["network_id"] = self.network_b

        self.manager.create_vm(
            config,
            self.context_b,
        )

        self.assertEqual(
            len(self.manager.list_vms(self.admin)),
            2,
        )

        self.assertEqual(
            len(self.manager.list_vms(self.context_a)),
            1,
        )

        self.assertEqual(
            len(self.manager.list_vms(self.context_b)),
            1,
        )

    def test_regular_user_host_metrics_denied(self):

        self.assert_error(
            "FORBIDDEN",
            self.manager.get_host_metrics,
            self.context_b,
        )

    # ==========================================
    # SECTION 6: TENANT SECURITY
    # ==========================================

    def test_cross_tenant_all_operations(self):

        vm = self.create_vm()
        vm_id = vm["vm_id"]

        operations = [
            self.manager.start_vm,
            self.manager.shutdown_vm,
            self.manager.force_stop_vm,
            self.manager.restart_vm,
            self.manager.pause_vm,
            self.manager.resume_vm,
            self.manager.delete_vm,
            self.manager.get_vm_details,
            self.manager.get_vm_status,
            self.manager.get_vm_metrics,
            self.manager.release_storage,
        ]

        for operation in operations:

            with self.subTest(
                operation=operation.__name__
            ):

                self.assert_error(
                    "FORBIDDEN",
                    operation,
                    vm_id,
                    self.context_b,
                )

        self.assert_error(
            "FORBIDDEN",
            self.manager.update_vm_resources,
            vm_id,
            {"vcpu": 4},
            self.context_b,
        )

    def test_disabled_account_cannot_manage_vm(self):

        vm = self.create_vm()

        disabled = TrustedContext(
            actor_id=self.owner_a,
            active=False,
        )

        self.assert_error(
            "ACCOUNT_DISABLED",
            self.manager.start_vm,
            vm["vm_id"],
            disabled,
        )

        self.assert_error(
            "ACCOUNT_DISABLED",
            self.manager.get_vm_details,
            vm["vm_id"],
            disabled,
        )

        self.assert_error(
            "ACCOUNT_DISABLED",
            self.manager.list_vms,
            disabled,
        )

    def test_invalid_trusted_context(self):

        fake_context = {
            "actor_id": self.owner_a,
            "active": True,
        }

        self.assert_error(
            "FORBIDDEN",
            self.manager.create_vm,
            self.config,
            fake_context,
        )

    def test_revoked_network_blocks_start(self):

        vm = self.create_vm()

        manager = self.new_manager(
            networks={}
        )

        self.assert_error(
            "NETWORK_FORBIDDEN",
            manager.start_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_revoked_network_blocks_resume(self):

        vm = self.create_vm(start=True)

        self.manager.pause_vm(
            vm["vm_id"], self.context_a
        )

        manager = self.new_manager(
            networks={}
        )

        self.assert_error(
            "NETWORK_FORBIDDEN",
            manager.resume_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_revoked_network_blocks_restart(self):

        vm = self.create_vm(start=True)

        manager = self.new_manager(
            networks={}
        )

        self.assert_error(
            "NETWORK_FORBIDDEN",
            manager.restart_vm,
            vm["vm_id"],
            self.context_a,
        )

    # ==========================================
    # SECTION 7: INPUT VALIDATION
    # ==========================================

    def test_invalid_uuid(self):

        self.assert_error(
            "INVALID_ID",
            self.manager.get_vm_details,
            "invalid-uuid",
            self.context_a,
        )

    def test_nonexistent_vm(self):

        self.assert_error(
            "NOT_FOUND",
            self.manager.get_vm_details,
            str(uuid4()),
            self.context_a,
        )

    def test_invalid_names(self):

        invalid_names = [
            "",
            "../host",
            "VM<script>",
            "A" * 65,
            "VM\nName",
            None,
            123,
        ]

        for name in invalid_names:

            with self.subTest(name=name):

                config = dict(self.config)
                config["name"] = name

                self.assert_error(
                    "INVALID_NAME",
                    self.manager.create_vm,
                    config,
                    self.context_a,
                )

    def test_invalid_resource_types(self):

        invalid_values = [
            "2",
            2.5,
            True,
            None,
        ]

        for value in invalid_values:

            with self.subTest(value=value):

                config = dict(self.config)
                config["vcpu"] = value

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.create_vm,
                    config,
                    self.context_a,
                )

    def test_invalid_boolean_fields(self):

        for field in ("start", "ssh", "vnc"):

            with self.subTest(field=field):

                config = dict(self.config)
                config[field] = "true"

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.create_vm,
                    config,
                    self.context_a,
                )

    def test_missing_required_fields(self):

        required = [
            "name",
            "os_id",
            "vcpu",
            "ram_mib",
            "disk_gib",
            "network_id",
        ]

        for field in required:

            with self.subTest(field=field):

                config = dict(self.config)
                del config[field]

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.create_vm,
                    config,
                    self.context_a,
                )

    def test_forbidden_hypervisor_fields(self):

        forbidden = {
            "raw_xml": "<domain/>",
            "host_path": "/host/file",
            "qemu_flags": ["unsupported"],
            "host_device": "/dev/example",
            "owner_id": self.owner_b,
            "firmware": "custom",
            "privileged": True,
        }

        for field, value in forbidden.items():

            with self.subTest(field=field):

                config = dict(self.config)
                config[field] = value

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.create_vm,
                    config,
                    self.context_a,
                )

    def test_forbidden_update_fields(self):

        vm = self.create_vm()

        invalid_updates = [
            {"owner_id": self.owner_b},
            {"network_id": self.network_b},
            {"os_id": "windows-11"},
            {"state": "running"},
            {"domain_xml": "<domain/>"},
        ]

        for update in invalid_updates:

            with self.subTest(update=update):

                self.assert_error(
                    "INVALID_CONFIG",
                    self.manager.update_vm_resources,
                    vm["vm_id"],
                    update,
                    self.context_a,
                )

    # ==========================================
    # SECTION 8: DISK SECURITY
    # ==========================================

    def test_disk_cross_owner_inspection_denied(self):

        manager = DiskManager()

        disk = manager.create_overlay(
            str(uuid4()),
            self.owner_a,
            "ubuntu",
            30,
        )

        self.assert_error(
            "FORBIDDEN",
            manager.inspect_disk,
            disk,
            self.owner_b,
        )

    def test_disk_cross_owner_resize_denied(self):

        manager = DiskManager()

        disk = manager.create_overlay(
            str(uuid4()),
            self.owner_a,
            "ubuntu",
            30,
        )

        self.assert_error(
            "FORBIDDEN",
            manager.resize_disk,
            disk,
            self.owner_b,
            40,
        )

    def test_disk_cross_owner_delete_denied(self):

        manager = DiskManager()

        disk = manager.create_overlay(
            str(uuid4()),
            self.owner_a,
            "ubuntu",
            30,
        )

        self.assert_error(
            "FORBIDDEN",
            manager.delete_disk,
            disk,
            self.owner_b,
        )

        self.assertTrue(disk["allocated"])

    def test_base_image_is_protected(self):

        manager = DiskManager()

        self.assert_error(
            "PROTECTED_TEMPLATE",
            manager.delete_base_image,
            "ubuntu",
        )

    def test_resize_deleted_disk_denied(self):

        manager = DiskManager()

        disk = manager.create_overlay(
            str(uuid4()),
            self.owner_a,
            "ubuntu",
            30,
        )

        manager.delete_disk(
            disk,
            self.owner_a,
        )

        self.assert_error(
            "DISK_MISSING",
            manager.resize_disk,
            disk,
            self.owner_a,
            40,
        )

    def test_release_storage_before_delete_denied(self):

        vm = self.create_vm()

        self.assert_error(
            "INVALID_STATE",
            self.manager.release_storage,
            vm["vm_id"],
            self.context_a,
        )

    def test_delete_is_idempotent(self):

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
        )

        first_count = len(
            self.manager.get_pending_events()
        )

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
        )

        second_count = len(
            self.manager.get_pending_events()
        )

        self.assertEqual(
            first_count,
            second_count,
        )

    def test_storage_release_is_idempotent(self):

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
            retain_disk=True,
        )

        self.manager.release_storage(
            vm["vm_id"],
            self.context_a,
        )

        self.manager.release_storage(
            vm["vm_id"],
            self.context_a,
        )

        events = self.manager.get_pending_events()

        released = [
            event for event in events
            if event["event_type"] == "storage_released"
        ]

        self.assertEqual(len(released), 1)

    # ==========================================
    # SECTION 9: RUNTIME ACCURACY
    # ==========================================

    def test_exact_runtime_calculation(self):

        tracker = RuntimeTracker()
        runtime = tracker.initialize()

        t0 = datetime(
            2026, 1, 1,
            tzinfo=timezone.utc,
        )

        with patch.object(
            tracker,
            "now",
            return_value=t0,
        ):

            tracker.transition(
                runtime,
                "stopped",
                "running",
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(seconds=60),
        ):

            tracker.transition(
                runtime,
                "running",
                "paused",
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(seconds=90),
        ):

            tracker.transition(
                runtime,
                "paused",
                "running",
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(seconds=210),
        ):

            tracker.transition(
                runtime,
                "running",
                "stopped",
            )

            result = tracker.get_runtime(runtime)

        self.assertEqual(
            result["running_seconds"],
            180.0,
        )

        self.assertEqual(
            result["paused_seconds"],
            30.0,
        )

        self.assertEqual(
            result["compute_reserved_seconds"],
            210.0,
        )

        self.assertEqual(
            result["current_uptime_seconds"],
            0.0,
        )

    def test_restart_preserves_accumulated_runtime(self):

        tracker = RuntimeTracker()
        runtime = tracker.initialize()

        t0 = datetime(
            2026, 1, 1,
            tzinfo=timezone.utc,
        )

        with patch.object(
            tracker,
            "now",
            return_value=t0,
        ):

            tracker.transition(
                runtime,
                "stopped",
                "running",
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(seconds=100),
        ):

            tracker.transition(
                runtime,
                "running",
                "running",
                restart=True,
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(seconds=150),
        ):

            result = tracker.get_runtime(runtime)

        self.assertEqual(
            result["running_seconds"],
            150.0,
        )

        self.assertEqual(
            result["current_uptime_seconds"],
            50.0,
        )

    def test_stopped_runtime_does_not_increase(self):

        tracker = RuntimeTracker()
        runtime = tracker.initialize()

        t0 = datetime(
            2026, 1, 1,
            tzinfo=timezone.utc,
        )

        with patch.object(
            tracker,
            "now",
            return_value=t0,
        ):

            tracker.transition(
                runtime,
                "stopped",
                "running",
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(seconds=10),
        ):

            tracker.transition(
                runtime,
                "running",
                "stopped",
            )

        with patch.object(
            tracker,
            "now",
            return_value=t0 + timedelta(hours=2),
        ):

            result = tracker.get_runtime(runtime)

        self.assertEqual(
            result["running_seconds"],
            10.0,
        )

    # ==========================================
    # SECTION 10: BILLING EVENTS
    # ==========================================

    def test_complete_event_order(self):

        vm = self.create_vm()
        vm_id = vm["vm_id"]

        self.manager.start_vm(
            vm_id, self.context_a
        )

        self.manager.pause_vm(
            vm_id, self.context_a
        )

        self.manager.resume_vm(
            vm_id, self.context_a
        )

        self.manager.restart_vm(
            vm_id, self.context_a
        )

        self.manager.shutdown_vm(
            vm_id, self.context_a
        )

        self.manager.update_vm_resources(
            vm_id,
            {"disk_gib": 40},
            self.context_a,
        )

        self.manager.delete_vm(
            vm_id, self.context_a
        )

        events = self.manager.get_pending_events()

        actual = [
            event["event_type"]
            for event in events
        ]

        expected = [
            "storage_allocated",
            "started",
            "paused",
            "resumed",
            "restarted",
            "stopped",
            "allocation_changed",
            "deleted",
            "storage_released",
        ]

        self.assertEqual(actual, expected)

    def test_event_sequences_are_ordered(self):

        vm = self.create_vm()

        self.manager.start_vm(
            vm["vm_id"], self.context_a
        )

        self.manager.shutdown_vm(
            vm["vm_id"], self.context_a
        )

        events = self.manager.get_pending_events()

        sequences = [
            event["source_sequence"]
            for event in events
        ]

        self.assertEqual(
            sequences,
            sorted(set(sequences)),
        )

    def test_event_required_fields(self):

        vm = self.create_vm()

        event = self.manager.get_pending_events()[0]

        required = {
            "event_id",
            "owner_id",
            "resource_id",
            "resource_type",
            "event_type",
            "occurred_at",
            "state_before",
            "state_after",
            "allocation",
            "source_sequence",
            "simulated",
        }

        self.assertTrue(
            required.issubset(event)
        )

        self.assertEqual(
            event["resource_id"],
            vm["vm_id"],
        )

        self.assertEqual(
            event["owner_id"],
            self.owner_a,
        )

        self.assertEqual(
            event["resource_type"],
            "vm",
        )

        timestamp = datetime.fromisoformat(
            event["occurred_at"]
        )

        self.assertEqual(
            timestamp.utcoffset(),
            timedelta(0),
        )

    def test_event_allocation_snapshot(self):

        vm = self.create_vm()

        self.manager.update_vm_resources(
            vm["vm_id"],
            {
                "vcpu": 4,
                "ram_mib": 8192,
                "disk_gib": 40,
            },
            self.context_a,
        )

        events = self.manager.get_pending_events()

        self.assertEqual(
            events[-1]["allocation"],
            {
                "vcpu": 4,
                "ram_mib": 8192,
                "disk_gib": 40,
            },
        )

        self.assertEqual(
            events[0]["allocation"]["disk_gib"],
            30,
        )

    def test_storage_release_event_snapshot(self):

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
        )

        events = self.manager.get_pending_events()

        released = events[-1]

        self.assertEqual(
            released["event_type"],
            "storage_released",
        )

        self.assertEqual(
            released["allocation"]["disk_gib"],
            0,
        )

    def test_event_batch_limit(self):

        vm = self.create_vm(start=True)

        self.manager.shutdown_vm(
            vm["vm_id"], self.context_a
        )

        events = self.manager.get_pending_events(
            limit=2
        )

        self.assertEqual(len(events), 2)

    def test_acknowledge_unknown_event(self):

        result = self.manager.acknowledge_event(
            str(uuid4())
        )

        self.assertFalse(result)

    # ==========================================
    # SECTION 11: FAILURE AND ROLLBACK
    # ==========================================

    def test_failed_auto_start_rolls_back_creation(self):

        with patch.object(
            self.manager.hypervisor,
            "transition",
            side_effect=VMError(
                "START_FAILED",
                "Simulated start failure.",
            ),
        ):

            self.assert_error(
                "START_FAILED",
                self.create_vm,
                start=True,
            )

        self.assertEqual(
            self.manager.list_vms(self.context_a),
            [],
        )

        self.assertEqual(
            self.manager.get_pending_events(),
            [],
        )

    def test_failed_start_preserves_vm_state(self):

        vm = self.create_vm()

        with patch.object(
            self.manager.hypervisor,
            "transition",
            side_effect=VMError(
                "START_FAILED",
                "Simulated failure.",
            ),
        ):

            self.assert_error(
                "START_FAILED",
                self.manager.start_vm,
                vm["vm_id"],
                self.context_a,
            )

        result = self.manager.get_vm_status(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(
            result["state"],
            "stopped",
        )

    def test_event_failure_rolls_back_state_change(self):

        vm = self.create_vm()

        with patch.object(
            self.manager.store,
            "append_event",
            side_effect=VMError(
                "EVENT_FAILED",
                "Simulated event failure.",
            ),
        ):

            self.assert_error(
                "EVENT_FAILED",
                self.manager.start_vm,
                vm["vm_id"],
                self.context_a,
            )

        result = self.manager.get_vm_status(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(result["state"], "stopped")

        self.assertEqual(
            len(self.manager.get_pending_events()),
            1,
        )

    def test_failed_disk_resize_preserves_allocation(self):

        vm = self.create_vm()

        with patch.object(
            self.manager.disks,
            "resize_disk",
            side_effect=VMError(
                "RESIZE_FAILED",
                "Simulated disk failure.",
            ),
        ):

            self.assert_error(
                "RESIZE_FAILED",
                self.manager.update_vm_resources,
                vm["vm_id"],
                {"disk_gib": 40},
                self.context_a,
            )

        current = self.manager.get_vm_details(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(
            current["disk_gib"],
            30,
        )

    # ==========================================
    # SECTION 12: LIBVIRT XML
    # ==========================================

    def test_xml_resource_configuration(self):

        vm = self.create_vm()

        internal = self.get_internal_vm(
            vm["vm_id"]
        )

        xml = ET.fromstring(
            internal["domain_xml"]
        )

        self.assertEqual(
            xml.get("type"),
            "kvm",
        )

        self.assertEqual(
            xml.findtext("uuid"),
            vm["vm_id"],
        )

        self.assertEqual(
            xml.findtext("vcpu"),
            "2",
        )

        self.assertEqual(
            xml.findtext("memory"),
            "4096",
        )

        self.assertEqual(
            xml.find("memory").get("unit"),
            "MiB",
        )

    def test_xml_disk_configuration(self):

        vm = self.create_vm()

        internal = self.get_internal_vm(
            vm["vm_id"]
        )

        xml = ET.fromstring(
            internal["domain_xml"]
        )

        disk = xml.find("devices/disk")

        self.assertEqual(
            disk.find("driver").get("type"),
            "qcow2",
        )

        self.assertEqual(
            disk.find("target").get("bus"),
            "virtio",
        )

        self.assertEqual(
            disk.findtext("serial"),
            vm["vm_id"],
        )

    def test_xml_approved_network(self):

        vm = self.create_vm()

        internal = self.get_internal_vm(
            vm["vm_id"]
        )

        xml = ET.fromstring(
            internal["domain_xml"]
        )

        interface = xml.find(
            "devices/interface"
        )

        self.assertEqual(
            interface.get("type"),
            "network",
        )

        self.assertEqual(
            interface.find("source").get("network"),
            f"tenant-{self.network_a}",
        )

    def test_xml_vnc_is_local_only(self):

        vm = self.create_vm()

        internal = self.get_internal_vm(
            vm["vm_id"]
        )

        xml = ET.fromstring(
            internal["domain_xml"]
        )

        graphics = xml.find(
            "devices/graphics"
        )

        self.assertEqual(
            graphics.get("listen"),
            "127.0.0.1",
        )

        self.assertEqual(
            graphics.find("listen").get("address"),
            "127.0.0.1",
        )

    def test_xml_vnc_disabled(self):

        vm = self.create_vm(vnc=False)

        internal = self.get_internal_vm(
            vm["vm_id"]
        )

        xml = ET.fromstring(
            internal["domain_xml"]
        )

        self.assertIsNone(
            xml.find("devices/graphics")
        )

    def test_xml_windows11_secure_boot(self):

        vm = self.create_vm(
            os_id="windows-11",
            vcpu=4,
            ram_mib=8192,
            disk_gib=80,
        )

        internal = self.get_internal_vm(
            vm["vm_id"]
        )

        xml = ET.fromstring(
            internal["domain_xml"]
        )

        self.assertEqual(
            xml.find("os").get("firmware"),
            "efi",
        )

        firmware_features = {
            feature.get("name"): feature.get("enabled")
            for feature in xml.findall(
                "os/firmware/feature"
            )
        }

        self.assertEqual(
            firmware_features["secure-boot"],
            "yes",
        )

        self.assertEqual(
            firmware_features["enrolled-keys"],
            "yes",
        )

        self.assertEqual(
            xml.find("devices/tpm/backend").get("version"),
            "2.0",
        )

    def test_internal_xml_not_exposed(self):

        vm = self.create_vm()

        details = self.manager.get_vm_details(
            vm["vm_id"],
            self.context_a,
        )

        self.assertNotIn(
            "domain_xml",
            details,
        )

        self.assertNotIn(
            "network_ref",
            details,
        )

    # ==========================================
    # SECTION 13: DATABASE PERSISTENCE
    # ==========================================

    def test_running_vm_persists_after_reopen(self):

        vm = self.create_vm(start=True)

        manager = self.new_manager()

        result = manager.get_vm_details(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(
            result["state"],
            "running",
        )

        self.assertEqual(
            result["owner_id"],
            self.owner_a,
        )

        self.assertEqual(
            result["runtime"]["running_since"],
            vm["runtime"]["running_since"],
        )

    def test_pending_events_persist_after_reopen(self):

        self.create_vm(start=True)

        original = self.manager.get_pending_events()

        manager = self.new_manager()

        recovered = manager.get_pending_events()

        self.assertEqual(
            original,
            recovered,
        )

    def test_acknowledgment_persists_after_reopen(self):

        self.create_vm()

        event = self.manager.get_pending_events()[0]

        self.manager.acknowledge_event(
            event["event_id"]
        )

        manager = self.new_manager()

        self.assertEqual(
            manager.get_pending_events(),
            [],
        )

    def test_retained_disk_persists_after_reopen(self):

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
            retain_disk=True,
        )

        manager = self.new_manager()

        result = manager.get_vm_details(
            vm["vm_id"],
            self.context_a,
        )

        self.assertTrue(
            result["disk"]["allocated"]
        )

        metrics = manager.get_host_metrics(
            self.context_a
        )

        self.assertEqual(
            metrics["allocated"]["disk_gib"],
            30,
        )

    # ==========================================
    # SECTION 14: INVALID STATE TRANSITIONS
    # ==========================================

    def test_start_running_vm_denied(self):

        vm = self.create_vm(start=True)

        self.assert_error(
            "INVALID_STATE",
            self.manager.start_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_delete_running_vm_denied(self):

        vm = self.create_vm(start=True)

        self.assert_error(
            "INVALID_STATE",
            self.manager.delete_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_resume_stopped_vm_denied(self):

        vm = self.create_vm()

        self.assert_error(
            "INVALID_STATE",
            self.manager.resume_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_start_deleted_vm_denied(self):

        vm = self.create_vm()

        self.manager.delete_vm(
            vm["vm_id"],
            self.context_a,
        )

        self.assert_error(
            "INVALID_STATE",
            self.manager.start_vm,
            vm["vm_id"],
            self.context_a,
        )

    def test_force_stop_paused_vm(self):

        vm = self.create_vm(start=True)

        self.manager.pause_vm(
            vm["vm_id"],
            self.context_a,
        )

        result = self.manager.force_stop_vm(
            vm["vm_id"],
            self.context_a,
        )

        self.assertEqual(
            result["state"],
            "stopped",
        )

    # ==========================================
    # SECTION 15: MONITORING AND ENVIRONMENT
    # ==========================================

    def test_host_vm_state_counts(self):

        vm1 = self.create_vm(
            name="Running-VM",
            start=True,
        )

        vm2 = self.create_vm(
            name="Paused-VM",
            start=True,
        )

        self.create_vm(
            name="Stopped-VM"
        )

        self.manager.pause_vm(
            vm2["vm_id"],
            self.context_a,
        )

        metrics = self.manager.get_host_metrics(
            self.context_a
        )

        self.assertEqual(
            metrics["running_vms"], 1
        )

        self.assertEqual(
            metrics["paused_vms"], 1
        )

        self.assertEqual(
            metrics["stopped_vms"], 1
        )

    def test_monitor_does_not_fabricate_metrics(self):

        vm = self.create_vm(start=True)

        metrics = self.manager.get_vm_metrics(
            vm["vm_id"],
            self.context_a,
        )

        unavailable = [
            "cpu_usage_percent",
            "guest_ram_used_mib",
            "disk_read_bytes",
            "disk_write_bytes",
            "network_rx_bytes",
            "network_tx_bytes",
        ]

        for field in unavailable:

            with self.subTest(field=field):

                self.assertIsNone(metrics[field])

        self.assertFalse(
            metrics["metrics_available"]
        )

    def test_mock_denied_in_non_development_environment(self):

        environments = [
            "production",
            "staging",
            "unknown",
        ]

        for environment in environments:

            with self.subTest(environment=environment):

                with patch.dict(
                    os.environ,
                    {"APP_ENV": environment},
                ):

                    self.assert_error(
                        "MOCK_DISABLED",
                        connect_libvirt,
                        "mock",
                    )

    def test_health_check_is_explicitly_simulated(self):

        result = self.manager.health_check()

        self.assertEqual(
            result["status"],
            "healthy",
        )

        self.assertEqual(
            result["mode"],
            "mock",
        )

        self.assertFalse(
            result["real_vm_execution"]
        )

        self.assertFalse(
            result["hypervisor"]["real_hypervisor"]
        )


if __name__ == "__main__":
    unittest.main()