import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from virtualization import host_reboot_probe
from virtualization.event_store import EventStore
from virtualization.real_event_store import RealEventStore
from virtualization.recovery_manager import RecoveryManager
from virtualization.tests.test_real_reconciliation_unit import SimulatedLab
from virtualization.validators import TrustedContext, VMError


class TestRealUsageCheckpoints(unittest.TestCase):

    def setUp(self):

        tmp = tempfile.TemporaryDirectory()

        self.addCleanup(tmp.cleanup)

        self.root = Path(tmp.name)

        self.lab = SimulatedLab(self.root)

        self.recovery = RecoveryManager(self.lab)

        self.vm_id = str(uuid4())

        self.owner = str(uuid4())

        self.vm = {
            "vm_id": self.vm_id,
            "owner_id": self.owner,
            "state": "running",
            "simulated": False,
            "vcpu": 2,
            "ram_mib": 2048,
            "disk_gib": 5,

            "runtime": self.lab.runtime.initialize(),

            "disk": {
                "disk_id": self.vm_id,
                "owner_id": self.owner,
                "allocated": True,
            },
        }

        self.lab.actual = "running"

        self.lab.runtime.observe(
            self.vm["runtime"],
            "running",
            "2026-01-01T00:00:00+00:00",
        )

        path = self.lab.disk_path(
            self.owner,
            self.vm_id,
        )

        path.parent.mkdir(parents=True)

        path.touch()

        self.save()

    def save(self):

        with self.lab.store.transaction() as conn:

            self.lab.store.save_vm(
                conn,
                self.vm,
            )

    def checkpoint(
        self,
        stamp,
        *,
        continuous=True,
        valid=True,
    ):

        # Unit-test double only: no real guest is running.

        with patch(
            "virtualization.recovery_manager.utc_now",
            return_value=stamp,
        ), patch.object(
            self.recovery,
            "_verified_config",

            side_effect=(
                None
                if valid
                else VMError(
                    "CONFIG_MISMATCH",
                    "Injected",
                )
            ),

            return_value={
                "vcpu": 2,
                "ram_mib": 2048,
            },
        ):

            return self.recovery.reconcile(
                continuous=continuous
            )

    def test_confirmed_checkpoint_and_replay(self):

        stamp = "2026-01-01T00:00:10+00:00"

        report = self.checkpoint(stamp)

        self.assertIn(
            self.vm_id,
            report["usage_checkpoints"],
        )

        event = self.lab.store.pending_events()[0]

        self.assertEqual(
            event["event_type"],
            "usage_checkpoint",
        )

        self.assertFalse(
            event["uncertain"]
        )

        self.assertEqual(
            event["reconciliation"]["interval"]["running_seconds"],
            10,
        )

        self.checkpoint(stamp)

        self.assertEqual(
            len(self.lab.store.pending_events()),
            1,
        )

        store = RealEventStore(
            self.root / "test.db"
        )

        self.assertEqual(
            store.pending_events()[0]["event_id"],
            event["event_id"],
        )

        self.assertTrue(
            store.acknowledge_event(
                event["event_id"]
            )
        )

        self.assertEqual(
            store.pending_events(),
            [],
        )

    def test_unconfirmed_gap_not_counted(self):

        self.checkpoint(
            "2026-01-01T00:00:10+00:00",
            continuous=False,
        )

        self.assertEqual(
            self.lab.store.pending_events(),
            [],
        )

        self.checkpoint(
            "2026-01-01T00:00:20+00:00"
        )

        event = self.lab.store.pending_events()[0]

        usage = event["reconciliation"]["usage"]

        self.assertEqual(
            usage["uncertain_seconds"],
            10,
        )

        self.assertEqual(
            usage["running_seconds"],
            10,
        )

    def test_wrong_configuration_does_not_emit_confirmed_usage(self):

        report = self.checkpoint(
            "2026-01-01T00:00:10+00:00",
            valid=False,
        )

        self.assertTrue(
            report["errors"]
        )

        self.assertEqual(
            self.lab.store.pending_events(),
            [],
        )

    def test_paused_interval(self):

        self.vm["state"] = "paused"

        self.lab.actual = "paused"

        self.vm["runtime"] = self.lab.runtime.initialize()

        self.lab.runtime.observe(
            self.vm["runtime"],
            "paused",
            "2026-01-01T00:00:00+00:00",
        )

        self.save()

        self.checkpoint(
            "2026-01-01T00:00:10+00:00"
        )

        interval = (
            self.lab.store.pending_events()[0]
            ["reconciliation"]["interval"]
        )

        self.assertEqual(
            interval["running_seconds"],
            0,
        )

        self.assertEqual(
            interval["paused_seconds"],
            10,
        )

    def test_corrupt_record_recovery_inventory(self):

        broken_id = str(uuid4())

        with self.lab.store.transaction() as conn:

            conn.execute("""
                INSERT INTO virtual_machines (
                    vm_id,
                    payload
                )
                VALUES (?, ?)
            """, (
                broken_id,
                "invalid-json",
            ))

        self.lab.store = RealEventStore(
            self.root / "test.db"
        )

        report = self.checkpoint(
            "2026-01-01T00:00:10+00:00"
        )

        self.assertIn(
            {
                "vm_id": broken_id,
                "code": "CORRUPT_VM_PAYLOAD",
            },
            report["errors"],
        )

        self.assertEqual(
            self.lab.store.pending_events(),
            [],
        )

        with self.lab.store.transaction() as conn:

            self.assertEqual(
                self.lab.store.get_vm(
                    conn,
                    self.vm_id,
                )["vm_id"],
                self.vm_id,
            )

            with self.assertRaises(VMError):

                self.lab.store.list_vms(conn)

    def test_corrupt_event_blocks_outbox(self):

        with self.lab.store.transaction() as conn:

            conn.execute("""
                INSERT INTO vm_events (
                    event_id,
                    vm_id,
                    payload
                )
                VALUES (?, ?, ?)
            """, (
                str(uuid4()),
                self.vm_id,
                "invalid-json",
            ))

        store = RealEventStore(
            self.root / "test.db"
        )

        with self.assertRaises(VMError):

            store.pending_events()

    def test_mock_database_cannot_be_adopted(self):

        db = self.root / "mock.db"

        mock = EventStore(db)

        with mock.transaction() as conn:

            mock.save_vm(
                conn,
                {
                    "vm_id": str(uuid4()),
                    "simulated": True,
                },
            )

        with self.assertRaises(RuntimeError):

            RealEventStore(db)


class TestHostRebootProbeUnit(unittest.TestCase):

    def test_same_boot_is_rejected_before_reconciliation(self):

        host = str(uuid4())

        owner = TrustedContext(
            actor_id=str(uuid4())
        )

        manager = Mock()

        with patch.object(
            host_reboot_probe,
            "load_marker",
            return_value={
                "stage": "running_before_reboot",
                "host_boot_id": host,
            },
        ), patch.object(
            host_reboot_probe,
            "boot_id",
            return_value=host,
        ):

            with self.assertRaises(VMError) as error:

                host_reboot_probe.after(
                    manager,
                    owner,
                    Mock(),
                )

        self.assertEqual(
            error.exception.code,
            "REBOOT_UNCONFIRMED",
        )

        manager._get_vm.assert_not_called()

    def test_failed_creation_preserves_prepared_probe_identity(self):

        owner = TrustedContext(
            actor_id=str(uuid4())
        )

        manager = Mock()

        manager.create_vm.side_effect = VMError(
            "LAB_INJECTED",
            "Test",
        )

        settings = {
            "demo_vm": {},
        }

        with tempfile.TemporaryDirectory() as tmp:

            path = Path(tmp) / "probe.json"

            with patch.object(
                host_reboot_probe,
                "save_marker",
            ) as save, patch.object(
                host_reboot_probe,
                "boot_id",
                return_value=str(uuid4()),
            ):

                with self.assertRaises(VMError):

                    host_reboot_probe.before(
                        manager,
                        owner,
                        settings,
                        path,
                    )

        record = save.call_args.args[1]

        self.assertEqual(
            record["stage"],
            "prepared",
        )

        self.assertEqual(
            record["vm_id"],
            manager.create_vm.call_args.args[0]["vm_id"],
        )

        manager.start_vm.assert_not_called()


if __name__ == "__main__":
    unittest.main()