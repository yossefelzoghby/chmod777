import os
import tempfile
import threading
import time
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from virtualization.real_libvirt_connection import RealLibvirtConnection
from virtualization.recovery_manager import RecoveryManager
from virtualization.tests.test_real_reconciliation_unit import SimulatedLab
from virtualization.validators import VMError


class FakeLibvirtError(Exception):
    pass


class TestConnectionRecoveryUnit(unittest.TestCase):

    def setUp(self):

        self.adapter = RealLibvirtConnection.__new__(
            RealLibvirtConnection
        )

        self.adapter.libvirt = SimpleNamespace(
            libvirtError=FakeLibvirtError,
            open=Mock(),
        )

        self.adapter.uri = "qemu:///system"

        self.adapter.connection = None

        self.adapter.lock = threading.RLock()

        self.vm_id = str(uuid4())

    def test_dead_connection_replaced(self):

        dead, live = Mock(), Mock()

        dead.isAlive.return_value = 0

        live.isAlive.return_value = 1

        self.adapter.connection = dead

        self.adapter.libvirt.open.return_value = live

        self.assertIs(
            self.adapter._connect(),
            live,
        )

        dead.close.assert_called_once()

        self.assertIs(
            self.adapter._connect(),
            live,
        )

        self.adapter.libvirt.open.assert_called_once()

    def test_failed_close_does_not_leave_cached_connection(self):

        conn = Mock()

        conn.close.side_effect = FakeLibvirtError

        self.adapter.connection = conn

        self.adapter.close()

        self.assertIsNone(
            self.adapter.connection
        )

    def test_new_dead_connection_is_rejected(self):

        conn = Mock()

        conn.isAlive.return_value = 0

        self.adapter.libvirt.open.return_value = conn

        with self.assertRaises(VMError) as error:

            self.adapter.connect()

        self.assertEqual(
            error.exception.code,
            "LIBVIRT_UNAVAILABLE",
        )

        self.assertIsNone(
            self.adapter.connection
        )

        conn.close.assert_called_once()

    def test_state_observation_recovers_after_transient_failure(self):

        self.adapter.get_state = Mock(
            side_effect=[
                VMError(
                    "LIBVIRT_UNAVAILABLE",
                    "Injected",
                ),
                "running",
            ]
        )

        with patch(
            "virtualization.real_libvirt_connection.time.sleep"
        ):

            result = self.adapter._wait_for_state(
                self.vm_id,
                "running",
                timeout=5,
            )

        self.assertEqual(
            result,
            "running",
        )

        self.assertEqual(
            self.adapter.get_state.call_count,
            2,
        )

    def test_persistent_disconnect_is_not_success(self):

        self.adapter.get_state = Mock(
            side_effect=VMError(
                "LIBVIRT_UNAVAILABLE",
                "Injected",
            )
        )

        with patch(
            "virtualization.real_libvirt_connection.time.monotonic",
            side_effect=[
                0,
                0.01,
                0.02,
                1.1,
            ],
        ), patch(
            "virtualization.real_libvirt_connection.time.sleep"
        ):

            with self.assertRaises(VMError) as error:

                self.adapter._wait_for_state(
                    self.vm_id,
                    "running",
                    timeout=1,
                )

        self.assertEqual(
            error.exception.code,
            "STATE_OBSERVATION_UNAVAILABLE",
        )

    def test_shutdown_timeout_never_automatically_destroys_guest(self):

        domain = Mock()

        self.adapter.get_domain = Mock(
            return_value=domain
        )

        self.adapter._state = Mock(
            return_value="running"
        )

        self.adapter._wait_for_state = Mock(
            side_effect=VMError(
                "STATE_TIMEOUT",
                "Injected",
            )
        )

        with self.assertRaises(VMError) as error:

            self.adapter.transition(
                self.vm_id,
                "shutdown",
            )

        self.assertEqual(
            error.exception.code,
            "STATE_TIMEOUT",
        )

        domain.shutdown.assert_called_once()

        domain.destroy.assert_not_called()

    def test_restart_does_not_start_when_shutdown_unconfirmed(self):

        domain = Mock()

        self.adapter.get_domain = Mock(
            return_value=domain
        )

        self.adapter._state = Mock(
            return_value="running"
        )

        self.adapter._wait_for_state = Mock(
            side_effect=VMError(
                "STATE_TIMEOUT",
                "Injected",
            )
        )

        with self.assertRaises(VMError):

            self.adapter.transition(
                self.vm_id,
                "restart",
            )

        domain.shutdown.assert_called_once()

        domain.create.assert_not_called()

        domain.destroy.assert_not_called()

    def test_stopping_state_is_reconciled_without_claiming_shutdown(self):

        with tempfile.TemporaryDirectory() as tmp:

            lab = SimulatedLab(Path(tmp))

            recovery = RecoveryManager(lab)

            owner = str(uuid4())

            path = lab.disk_path(
                owner,
                self.vm_id,
            )

            path.parent.mkdir(parents=True)

            path.touch()

            vm = {
                "vm_id": self.vm_id,
                "owner_id": owner,
                "state": "running",
                "simulated": False,
                "vcpu": 2,
                "ram_mib": 2048,
                "disk_gib": 5,

                "disk": {
                    "allocated": True,
                },

                "runtime": lab.runtime.initialize(),

                "pending_operation": {
                    "action": "shutdown",
                },
            }

            with lab.store.transaction() as conn:

                lab.store.save_vm(
                    conn,
                    vm,
                )

            lab.actual = "stopping"

            with patch.object(
                recovery,
                "_verified_config",
                return_value={
                    "vcpu": 2,
                    "ram_mib": 2048,
                    "state": "stopping",
                },
            ):

                report = recovery.reconcile()

            self.assertIn(
                self.vm_id,
                report["reconciled"],
            )

            stored = lab._all()[0]

            self.assertEqual(
                stored["state"],
                "stopping",
            )

            self.assertIsNone(
                stored["pending_operation"]
            )

            event = lab.store.pending_events()[0]

            self.assertEqual(
                event["event_type"],
                "operation_reconciled",
            )

            self.assertTrue(
                event["uncertain"]
            )


@unittest.skipUnless(
    os.getenv("RUN_REAL_VM_TESTS") == "1",
    "Requires explicitly authorized Ubuntu KVM lab",
)
class TestConnectionRecoveryAcceptance(unittest.TestCase):

    """Real disposable domains; failure injection is explicitly identified."""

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

        self.addCleanup(
            self.m.hypervisor.close
        )

        self.recovery = RecoveryManager(self.m)

        config = dict(
            self.settings["demo_vm"],
            vm_id=str(uuid4()),
            start=False,
        )

        self.vm_id = config["vm_id"]

        self.addCleanup(self._cleanup)

        self.m.create_vm(
            config,
            self.owner,
        )

    def _cleanup(self):

        self.recovery.reconcile()

        try:

            vm = self.m.get_vm_details(
                self.vm_id,
                self.owner,
            )

        except VMError as exc:

            if exc.code == "NOT_FOUND":
                return

            raise

        self.assertFalse(
            vm["recovery_required"],
            f"Manual recovery: {self.vm_id}",
        )

        if vm["state"] in {
            "running",
            "paused",
            "stopping",
        }:

            self.m.force_stop_vm(
                self.vm_id,
                self.owner,
            )

        self.m.delete_vm(
            self.vm_id,
            self.owner,
            retain_disk=False,
        )

    def test_real_connection_reopens_after_injected_unavailability(self):

        adapter = self.m.hypervisor

        adapter.close()

        with patch.object(
            adapter.libvirt,
            "open",
            return_value=None,
        ):

            with self.assertRaises(VMError) as error:

                adapter.get_state(
                    self.vm_id
                )

            self.assertEqual(
                error.exception.code,
                "LIBVIRT_UNAVAILABLE",
            )

            self.assertEqual(
                self.m.get_vm_status(
                    self.vm_id,
                    self.owner,
                )["state"],
                "unknown",
            )

        self.assertEqual(
            adapter.get_state(self.vm_id),
            "stopped",
        )

        self.assertEqual(
            adapter.get_domain(self.vm_id).UUIDString(),
            self.vm_id,
        )

    def test_actual_poll_timeout_against_stopped_domain(self):

        adapter = self.m.hypervisor

        with self.assertRaises(VMError) as error:

            adapter._wait_for_state(
                self.vm_id,
                "running",
                timeout=0.2,
            )

        self.assertEqual(
            error.exception.code,
            "STATE_TIMEOUT",
        )

        self.assertEqual(
            adapter.get_state(self.vm_id),
            "stopped",
        )

    def test_shutdown_observation_failure_and_reconciliation(self):

        self.m.start_vm(
            self.vm_id,
            self.owner,
        )

        adapter = self.m.hypervisor

        # Send a real graceful shutdown.
        # Inject a failure only in state confirmation.

        with patch.object(
            adapter,
            "_wait_for_state",
            side_effect=VMError(
                "STATE_TIMEOUT",
                "Injected confirmation timeout.",
            ),
        ):

            with self.assertRaises(VMError) as error:

                self.m.shutdown_vm(
                    self.vm_id,
                    self.owner,
                )

        self.assertEqual(
            error.exception.code,
            "OPERATION_FAILED",
        )

        self.assertTrue(
            self.m.get_vm_details(
                self.vm_id,
                self.owner,
            )["recovery_required"]
        )

        deadline = time.monotonic() + 30

        while time.monotonic() < deadline:

            self.recovery.reconcile()

            vm = self.m.get_vm_details(
                self.vm_id,
                self.owner,
            )

            if (
                not vm["recovery_required"]
                and not vm["reconciliation_required"]
            ):

                self.assertIn(
                    vm["state"],
                    {
                        "running",
                        "stopping",
                        "stopped",
                    },
                )

                return

            time.sleep(1)

        self.fail(
            "Shutdown state was not reconciled; manual review required."
        )


if __name__ == "__main__":
    unittest.main()