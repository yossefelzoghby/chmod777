import tempfile
import unittest

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch

from virtualization.event_store import utc_now
from virtualization.real_event_store import RealEventStore
from virtualization.real_runtime_tracker import RealRuntimeTracker
from virtualization.real_monitor import RealMonitor
from virtualization.lifecycle_listener import LifecycleListener
from virtualization.recovery_manager import RecoveryManager
from virtualization.validators import VMError


class SimulatedLab:
    """Unit-test double only; this never proves KVM execution."""

    def __init__(self, root):
        self.store = RealEventStore(
            root / "test.db"
        )

        self.runtime = RealRuntimeTracker()

        self.actual = "stopped"

        self.instances = root / "instances"
        self.instances.mkdir()

        self.disk_path = lambda owner, vm: (
            self.instances
            / owner
            / vm
            / "disk.qcow2"
        )

        self.disks = SimpleNamespace(
            instances=self.instances,
            _disk_path=self.disk_path,
        )

        self.monitor = SimpleNamespace(
            reset_cpu_sample=lambda vm_id: None
        )

        self.hypervisor = SimpleNamespace(
            list_domains=lambda: [],
            get_state=self.state,
        )

    def state(self, vm_id):
        if self.actual is None:
            raise VMError(
                "NOT_FOUND",
                "Domain absent",
            )

        return self.actual

    def operation_lock(self):
        return nullcontext()

    def _all(self):
        with self.store.transaction() as conn:
            return self.store.list_vms(conn)


class TestRealReconciliationUnit(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

        self.addCleanup(
            self.tmp.cleanup
        )

        self.m = SimulatedLab(
            Path(self.tmp.name)
        )

        self.recovery = RecoveryManager(
            self.m
        )

        self.vm = {
            "vm_id": str(uuid4()),
            "owner_id": str(uuid4()),
            "state": "stopped",

            "vcpu": 1,
            "ram_mib": 512,
            "disk_gib": 5,

            "disk": {
                "allocated": False,
            },

            "runtime": self.m.runtime.initialize(),

            "simulated": False,
        }

        self.save()

    def save(self):
        with self.m.store.transaction() as conn:
            self.m.store.save_vm(
                conn,
                self.vm,
            )

    def test_observation_replay(self):
        self.m.actual = "running"

        event = {
            "observation_id": str(uuid4()),
            "vm_id": self.vm["vm_id"],
            "event": 2,
            "detail": 0,
            "state": "running",
            "observed_at": utc_now(),
        }

        self.recovery.record_observation(event)
        self.recovery.record_observation(event)

        self.recovery.reconcile()
        self.recovery.reconcile()

        self.assertEqual(
            len(self.m.store.pending_events()),
            1,
        )

        self.assertEqual(
            self.m._all()[0]["state"],
            "running",
        )

    def test_stale_event_does_not_rewind(self):
        self.vm["state"] = self.m.actual = "running"

        self.m.runtime.observe(
            self.vm["runtime"],
            "running",
            utc_now(),
        )

        self.save()

        self.recovery.record_observation({
            "vm_id": self.vm["vm_id"],
            "state": "stopped",
            "observed_at": "2020-01-01T00:00:00+00:00",
        })

        self.recovery.reconcile()

        self.assertEqual(
            self.m._all()[0]["state"],
            "running",
        )

    def test_empty_failed_creation_reconciled(self):
        self.vm.update(
            state="creating",
            pending_operation={
                "action": "create",
            },
        )

        self.m.actual = None

        self.save()

        self.recovery.reconcile()

        record = self.m._all()[0]

        self.assertIsNone(
            record["pending_operation"]
        )

        self.assertEqual(
            record["state"],
            "deleted",
        )

    def test_release_not_assumed(self):
        self.vm.update(
            state="deleted",
            pending_operation={
                "action": "release_storage",
            },
        )

        self.vm["disk"]["allocated"] = True

        self.m.actual = None

        self.save()

        report = self.recovery.reconcile()

        self.assertIn(
            self.vm["vm_id"],
            report["pending_operations"],
        )

        self.assertTrue(
            self.m._all()[0]["disk"]["allocated"]
        )

    def test_confirmed_and_uncertain_intervals(self):
        r = self.m.runtime.initialize()

        self.m.runtime.observe(
            r,
            "running",
            "2026-01-01T00:00:00+00:00",
        )

        self.m.runtime.observe(
            r,
            "running",
            "2026-01-01T00:01:00+00:00",
            continuity_confirmed=True,
        )

        self.m.runtime.observe(
            r,
            "paused",
            "2026-01-01T00:02:00+00:00",
        )

        self.m.runtime.observe(
            r,
            "stopped",
            "2026-01-01T00:03:00+00:00",
            continuity_confirmed=True,
        )

        usage = self.m.runtime.get_runtime(r)

        self.assertEqual(
            usage["running_seconds"],
            60,
        )

        self.assertEqual(
            usage["paused_seconds"],
            60,
        )

        self.assertEqual(
            usage["uncertain_seconds"],
            60,
        )

    def test_cpu_sample_and_stale_interval(self):
        monitor = RealMonitor(
            self.m.hypervisor,
            self.tmp.name,
        )

        vm_id = self.vm["vm_id"]

        with patch(
            "virtualization.real_monitor.time.monotonic_ns",

            side_effect=[
                0,
                10**9,
                70 * 10**9,
            ],
        ):
            self.assertIsNone(
                monitor._get_cpu_usage(
                    vm_id,
                    0,
                    1,
                )
            )

            self.assertEqual(
                monitor._get_cpu_usage(
                    vm_id,
                    500_000_000,
                    1,
                ),
                50.0,
            )

            self.assertIsNone(
                monitor._get_cpu_usage(
                    vm_id,
                    600_000_000,
                    1,
                )
            )

    def test_listener_records_callback(self):
        self.m.hypervisor.libvirt = SimpleNamespace(
            VIR_DOMAIN_EVENT_STARTED=2
        )

        listener = LifecycleListener(
            self.m
        )

        vm_id = self.vm["vm_id"]

        domain = SimpleNamespace(
            UUIDString=lambda: vm_id,
            name=lambda: f"vm-{vm_id}",
        )

        self.m.actual = "running"

        listener._callback(
            None,
            domain,
            2,
            0,
            None,
        )

        self.recovery.reconcile()

        events = self.m.store.pending_events()

        self.assertEqual(
            events[0]["reconciliation"]["state"],
            "running",
        )

        self.assertEqual(
            self.m._all()[0]["state"],
            "running",
        )