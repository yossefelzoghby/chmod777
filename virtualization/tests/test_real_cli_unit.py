import io
import json
import unittest

from contextlib import (
    redirect_stdout,
    redirect_stderr,
)

from unittest.mock import Mock, patch

from virtualization.standalone_real_demo import main
from virtualization.validators import VMError


VM_ID = "11111111-1111-4111-8111-111111111111"


class TestRealCLI(unittest.TestCase):

    def setUp(self):

        self.manager = Mock()

        self.context = object()

        self.settings = {
            "demo_vm": {
                "name": "Ubuntu-A",
                "os_id": "ubuntu",
                "ssh": True,
                "vnc": True,
            },

            "demo_vm_b": {
                "name": "Ubuntu-B",
                "os_id": "ubuntu",
                "ssh": True,
                "vnc": True,
            },
        }

        loader = patch(
            "virtualization.standalone_real_demo.load_manager",
            return_value=(
                self.manager,
                self.context,
                self.settings,
            ),
        )

        self.load = loader.start()

        self.addCleanup(loader.stop)

    def run_cli(self, *args):

        output = io.StringIO()

        with redirect_stdout(output):

            main([
                "--settings",
                "lab.json",
                *args,
            ])

        return json.loads(output.getvalue())

    def assert_invalid(self, *args):

        with redirect_stderr(io.StringIO()):

            with self.assertRaises(SystemExit) as error:

                self.run_cli(*args)

        self.assertEqual(
            error.exception.code,
            2,
        )

        self.load.assert_not_called()

    def test_update_delegates_and_closes(self):

        self.manager.update_vm_resources.return_value = {
            "state": "stopped",
        }

        result = self.run_cli(
            "update",
            "--vm-id",
            VM_ID,
            "--vcpu",
            "4",
            "--ram-mib",
            "4096",
            "--disk-gib",
            "40",
            "--confirm",
        )

        self.assertEqual(
            result["state"],
            "stopped",
        )

        self.manager.update_vm_resources.assert_called_once_with(
            VM_ID,
            {
                "vcpu": 4,
                "ram_mib": 4096,
                "disk_gib": 40,
            },
            self.context,
        )

        self.manager.hypervisor.close.assert_called_once()

    def test_update_requires_confirmation(self):

        self.assert_invalid(
            "update",
            "--vm-id",
            VM_ID,
            "--vcpu",
            "4",
        )

    def test_update_requires_changes(self):

        self.assert_invalid(
            "update",
            "--vm-id",
            VM_ID,
            "--confirm",
        )

    def test_metrics_samples_share_manager(self):

        self.manager.get_vm_metrics.side_effect = [
            {"cpu_usage_percent": None},
            {"cpu_usage_percent": 2.5},
        ]

        with patch(
            "virtualization.standalone_real_demo.time.sleep"
        ) as sleep:

            result = self.run_cli(
                "metrics",
                "--vm-id",
                VM_ID,
                "--samples",
                "2",
                "--interval",
                "1",
            )

        self.assertIsNone(
            result[0]["cpu_usage_percent"]
        )

        self.assertEqual(
            result[1]["cpu_usage_percent"],
            2.5,
        )

        self.assertEqual(
            self.manager.get_vm_metrics.call_count,
            2,
        )

        sleep.assert_called_once_with(1.0)

        self.load.assert_called_once()

        self.manager.hypervisor.close.assert_called_once()

    def test_invalid_sampling_stops_before_connection(self):

        self.assert_invalid(
            "metrics",
            "--vm-id",
            VM_ID,
            "--interval",
            "nan",
        )

    def test_windows_create_disables_ssh(self):

        self.manager.create_vm.return_value = {
            "state": "stopped",
        }

        self.run_cli(
            "--tenant",
            "b",
            "create",
            "--os-id",
            "windows-11",
            "--name",
            "Windows-B",
            "--no-ssh",
        )

        self.manager.create_vm.assert_called_once_with(
            {
                "name": "Windows-B",
                "os_id": "windows-11",
                "ssh": False,
                "vnc": True,
            },
            self.context,
        )

        self.assertTrue(
            self.settings["demo_vm_b"]["ssh"]
        )

        self.load.assert_called_once_with(
            "lab.json",
            "b",
        )

    def test_status_is_delegated(self):

        self.manager.get_vm_status.return_value = {
            "state": "running",
        }

        self.assertEqual(
            self.run_cli(
                "status",
                "--vm-id",
                VM_ID,
            )["state"],
            "running",
        )

        self.manager.get_vm_status.assert_called_once_with(
            VM_ID,
            self.context,
        )

    def test_provider_error_not_reported_as_success(self):

        self.manager.start_vm.side_effect = VMError(
            "OPERATION_FAILED",
            "VM operation failed.",
        )

        with redirect_stderr(io.StringIO()):

            with self.assertRaises(SystemExit) as error:

                self.run_cli(
                    "start",
                    "--vm-id",
                    VM_ID,
                )

        self.assertEqual(
            error.exception.code,
            1,
        )

        self.manager.hypervisor.close.assert_called_once()


if __name__ == "__main__":

    unittest.main()