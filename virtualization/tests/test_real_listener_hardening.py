import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from virtualization.lifecycle_listener import LifecycleListener
from virtualization.tests.test_real_reconciliation_unit import SimulatedLab


class TestListenerHardening(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()

        self.addCleanup(tmp.cleanup)

        self.manager = SimulatedLab(Path(tmp.name))

        self.manager.hypervisor.libvirt = SimpleNamespace(
            VIR_DOMAIN_EVENT_STOPPED=5,
            VIR_DOMAIN_EVENT_STOPPED_CRASHED=2,
        )

        self.listener = LifecycleListener(self.manager)

        self.report = {
            key: []
            for key in (
                "errors",
                "pending_operations",
                "missing_domains",
                "missing_disks",
                "orphan_domains",
                "orphan_disks",
            )
        }

    def test_initial_gap_is_consumed_but_new_gap_is_preserved(self):

        self.listener._mark(
            gap=True,
            connected=True,
        )

        def reconcile(**kwargs):
            self.assertFalse(kwargs["continuous"])

            self.listener._mark(gap=True)

            return self.report

        self.listener.recovery.reconcile = Mock(
            side_effect=reconcile,
        )

        self.listener.reconcile_once()

        self.assertTrue(
            self.listener.gap_detected.is_set()
        )

    def test_clean_connected_interval_allows_continuity(self):

        self.listener._mark(connected=True)

        self.listener.recovery.reconcile = Mock(
            return_value=self.report,
        )

        self.listener.reconcile_once()

        self.listener.recovery.reconcile.assert_called_once_with(
            continuous=True,
            max_gap_seconds=25,
        )

    def test_missing_disk_marks_gap(self):

        self.report["missing_disks"] = ["test"]

        self.listener.recovery.reconcile = Mock(
            return_value=self.report,
        )

        self.listener.reconcile_once()

        self.assertTrue(
            self.listener.gap_detected.is_set()
        )

    def test_callback_preserves_crash_reason(self):

        from uuid import uuid4

        vm_id = str(uuid4())

        domain = SimpleNamespace(
            UUIDString=lambda: vm_id,
            name=lambda: f"vm-{vm_id}",
        )

        self.listener.recovery.record_observation = Mock()

        self.listener._callback(
            None,
            domain,
            5,
            2,
            None,
        )

        observation = (
            self.listener.recovery
            .record_observation.call_args.args[0]
        )

        self.assertEqual(
            observation["event_kind"],
            "crashed",
        )

        self.assertEqual(
            observation["state"],
            "stopped",
        )

        self.assertTrue(
            self.listener.dirty.is_set()
        )

    def test_callback_failure_marks_gap(self):

        domain = Mock()

        domain.UUIDString.side_effect = RuntimeError

        self.listener._callback(
            None,
            domain,
            5,
            2,
            None,
        )

        self.assertTrue(
            self.listener.gap_detected.is_set()
        )

    def test_reconciliation_failure_marks_gap(self):

        self.listener.recovery.reconcile = Mock(
            side_effect=RuntimeError,
        )

        self.assertIsNone(
            self.listener.reconcile_once()
        )

        self.assertTrue(
            self.listener.gap_detected.is_set()
        )

    def test_invalid_interval_rejected(self):

        for value in (0, -1, 61, True, "1"):
            with (
                self.subTest(value=value),
                self.assertRaises(ValueError),
            ):
                LifecycleListener(
                    self.manager,
                    value,
                )


if __name__ == "__main__":
    unittest.main()