
import io
import tempfile
import unittest
import uuid

from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from provisioning.standalone_demo import main


class TestStandaloneDemo(unittest.TestCase):

    def run_demo(self, args):

        output = io.StringIO()

        with redirect_stdout(output):

            result = main(args)

        return result, output.getvalue()

    def test_catalog_demonstration(self):

        result, output = self.run_demo(["--catalog"])

        self.assertEqual(result, 0)

        self.assertIn("Total configurations: 13", output)
        self.assertIn("Locally verified: 11", output)
        self.assertIn("Production available: 0", output)
        self.assertIn("windows-11", output)
        self.assertIn("EXCLUDED", output)
        self.assertIn("Included configurations: 11", output)
        self.assertIn("Excluded configurations: 2", output)

    @patch("provisioning.standalone_demo.ProvisioningAdapter")
    def test_registered_master_verification(self, adapter_class):

        adapter = adapter_class.return_value

        adapter.validate_development_template.return_value = True

        result, output = self.run_demo(
            ["--verify", "ubuntu"]
        )

        self.assertEqual(result, 0)

        self.assertIn(
            "PASS: Registered master verified",
            output
        )

        adapter.validate_development_template.assert_called_once_with(
            "ubuntu"
        )

    @patch("provisioning.standalone_demo.ProvisioningAdapter")
    def test_unregistered_master_rejected(self, adapter_class):

        adapter = adapter_class.return_value

        adapter.validate_development_template.return_value = False

        result, output = self.run_demo(
            ["--verify", "ubuntu"]
        )

        self.assertEqual(result, 1)
        self.assertIn("FAIL:", output)

    @patch("provisioning.standalone_demo.ProvisioningAdapter")
    def test_preparation_requires_registration(self, adapter_class):

        adapter = adapter_class.return_value

        adapter.validate_development_template.return_value = False

        result, output = self.run_demo([
            "--prepare",
            "--ssh-public-key",
            "unused.pub"
        ])

        self.assertEqual(result, 1)

        self.assertIn(
            "Ubuntu master must be registered first",
            output
        )

        adapter.prepare_development_instance.assert_not_called()

    @patch("provisioning.standalone_demo.ProvisioningAdapter")
    def test_successful_demo_preparation(self, adapter_class):

        adapter = adapter_class.return_value

        adapter.validate_development_template.return_value = True

        adapter.prepare_development_instance.return_value = {
            "status": "prepared",
            "test_only": True,
            "approved_for_deployment": False,
            "disk_path": "/private/demo.qcow2",
            "seed_path": "/private/demo.iso"
        }

        with tempfile.TemporaryDirectory() as directory:

            key = Path(directory) / "demo.pub"

            key.write_text(
                "mock-public-key",
                encoding="utf-8"
            )

            result, output = self.run_demo([
                "--prepare",
                "--ssh-public-key",
                str(key)
            ])

        self.assertEqual(result, 0)

        self.assertIn(
            "PASS: Demo instance artifacts prepared",
            output
        )

        self.assertIn(
            '"approved_for_deployment": false',
            output
        )

        self.assertNotIn("/private/demo.qcow2", output)
        self.assertNotIn("/private/demo.iso", output)
        self.assertNotIn("mock-public-key", output)

        arguments = (
            adapter.prepare_development_instance
            .call_args.kwargs
        )

        uuid.UUID(arguments["vm_id"])

        uuid.UUID(
            arguments["trusted_context"]["owner_id"]
        )

        self.assertEqual(
            arguments["os_id"],
            "ubuntu"
        )

    @patch("provisioning.standalone_demo.ProvisioningAdapter")
    def test_unsafe_result_rejected(self, adapter_class):

        adapter = adapter_class.return_value

        adapter.validate_development_template.return_value = True

        adapter.prepare_development_instance.return_value = {
            "status": "prepared",
            "test_only": False,
            "approved_for_deployment": True
        }

        with tempfile.TemporaryDirectory() as directory:

            key = Path(directory) / "demo.pub"

            key.write_text("mock-public-key")

            result, output = self.run_demo([
                "--prepare",
                "--ssh-public-key",
                str(key)
            ])

        self.assertEqual(result, 1)

        self.assertNotIn(
            "PASS: Demo instance artifacts prepared",
            output
        )

    def test_required_public_key_argument(self):

        with redirect_stderr(io.StringIO()):

            with self.assertRaises(SystemExit) as error:

                main(["--prepare"])

        self.assertEqual(error.exception.code, 2)

    @patch("provisioning.standalone_demo.ProvisioningAdapter")
    def test_sensitive_error_details_hidden(self, adapter_class):

        adapter = adapter_class.return_value

        adapter.validate_development_template.side_effect = (
            RuntimeError("/private/sensitive/path")
        )

        result, output = self.run_demo([
            "--verify",
            "ubuntu"
        ])

        self.assertEqual(result, 1)

        self.assertIn("FAIL: RuntimeError", output)

        self.assertNotIn(
            "/private/sensitive/path",
            output
        )

    def test_conflicting_arguments_rejected(self):

        with redirect_stderr(io.StringIO()):

            with self.assertRaises(SystemExit) as error:

                main([
                    "--catalog",
                    "--verify",
                    "ubuntu"
                ])

        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":

    unittest.main()
