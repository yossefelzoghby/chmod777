
import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import Mock, patch

from provisioning.catalog_manager import get_template
from provisioning.template_registry import get_expected_metadata
from provisioning.integration_adapter import (
    ProvisioningAdapter,
    DEFERRED_SYSTEMS
)

from provisioning import registered_provisioning as rp


class TestWindows11Integration(unittest.TestCase):

    def setUp(self):

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        self.root = Path(directory.name)

        self.vm_id = str(uuid.uuid4())
        self.owner_id = str(uuid.uuid4())

        self.identity = {
            "hostname": "Win11Demo",
            "username": "tenant"
        }

        self.template = get_template("windows-11")

        self.context = {
            "owner_id": self.owner_id,
            "resources": self.template["resources"].copy()
        }

        self.registry = {
            "sha256": self.template["template_sha256"]
        }

    def create_artifacts(self):

        disk = self.root / "disk.qcow2"
        nvram = self.root / "vars.fd"
        firmware = self.root / "firmware.fd"
        tpm = self.root / "tpm"

        disk.touch()
        nvram.touch()
        firmware.touch()
        tpm.mkdir(exist_ok=True)

        return {
            "disk_path": str(disk),
            "nvram_path": str(nvram),
            "firmware_code": str(firmware),
            "tpm_state_path": str(tpm),
            "secure_boot": True,
            "tpm_required": True,
            "tpm_version": "2.0",
            "seed_path": None,
            "password": "SyntheticTestCredential"
        }

    def prepare(self, sink):

        return rp.prepare_registered_instance(
            self.vm_id,
            "windows-11",
            self.identity,
            self.context,
            credential_sink=sink
        )

    def test_catalog_and_registry_metadata(self):

        metadata = get_expected_metadata("windows-11")

        self.assertTrue(metadata["secure_boot"])
        self.assertTrue(metadata["tpm"])

        self.assertEqual(metadata["tpm_version"], "2.0")

        self.assertNotIn("windows-11", DEFERRED_SYSTEMS)

        self.assertFalse(
            ProvisioningAdapter().validate_template("windows-11")
        )

        self.assertFalse(metadata["approved_for_deployment"])

    def test_windows11_dispatch(self):

        artifacts = self.create_artifacts()

        sink = Mock()

        with patch.object(
            rp,
            "load_registered_template",
            return_value=self.registry
        ), patch.object(
            rp,
            "prepare_windows_test_vm",
            return_value=artifacts
        ) as prepare:

            result = self.prepare(sink)

        prepare.assert_called_once_with(
            vm_id=self.vm_id,
            os_id="windows-11",
            computer_name="WIN11DEMO",
            username="tenant",
            resources=self.context["resources"],
            expected_checksum=self.registry["sha256"]
        )

        self.assertEqual(result["status"], "prepared")
        self.assertTrue(result["secure_boot"])
        self.assertTrue(result["tpm_required"])
        self.assertEqual(result["tpm_version"], "2.0")
        self.assertIsNone(result["seed_path"])

        self.assertTrue(result["test_only"])
        self.assertFalse(result["approved_for_deployment"])

        self.assertNotIn("password", result)
        self.assertNotIn("SyntheticTestCredential", str(result))

        sink.assert_called_once_with(
            self.owner_id,
            self.vm_id,
            "SyntheticTestCredential"
        )

    def test_missing_credential_sink_rejected(self):

        with patch.object(
            rp,
            "prepare_windows_test_vm"
        ) as prepare:

            with self.assertRaises(ValueError):

                self.prepare(None)

        prepare.assert_not_called()

    def test_insecure_artifacts_rejected(self):

        invalid_configurations = [
            ("secure_boot", False),
            ("tpm_required", False),
            ("tpm_version", "1.2"),
            ("firmware_code", None),
            ("tpm_state_path", None),
            ("nvram_path", None)
        ]

        for field, value in invalid_configurations:

            with self.subTest(field=field):

                artifacts = self.create_artifacts()

                artifacts[field] = value

                sink = Mock()

                with patch.object(
                    rp,
                    "load_registered_template",
                    return_value=self.registry
                ), patch.object(
                    rp,
                    "prepare_windows_test_vm",
                    return_value=artifacts
                ):

                    with self.assertRaises(RuntimeError):

                        self.prepare(sink)

                sink.assert_not_called()

    def test_credential_failure_cleanup(self):

        artifacts = self.create_artifacts()

        sink = Mock(
            side_effect=RuntimeError("Delivery failed")
        )

        with patch.object(
            rp,
            "load_registered_template",
            return_value=self.registry
        ), patch.object(
            rp,
            "prepare_windows_test_vm",
            return_value=artifacts
        ):

            with self.assertRaises(RuntimeError):

                self.prepare(sink)

        self.assertFalse(
            Path(artifacts["disk_path"]).exists()
        )

        self.assertFalse(
            Path(artifacts["nvram_path"]).exists()
        )

        self.assertFalse(
            Path(artifacts["tpm_state_path"]).exists()
        )

        self.assertTrue(
            Path(artifacts["firmware_code"]).exists()
        )

    def test_nonempty_tpm_requires_reconciliation(self):

        artifacts = self.create_artifacts()

        state = Path(artifacts["tpm_state_path"])

        unexpected = state / "unexpected-state"
        unexpected.write_text("preserve for investigation")

        sink = Mock(
            side_effect=RuntimeError("Delivery failed")
        )

        with patch.object(
            rp,
            "load_registered_template",
            return_value=self.registry
        ), patch.object(
            rp,
            "prepare_windows_test_vm",
            return_value=artifacts
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "operator reconciliation"
            ):

                self.prepare(sink)

        self.assertTrue(unexpected.exists())

    def test_unregistered_windows11_rejected(self):

        sink = Mock()

        with patch.object(
            rp,
            "load_registered_template",
            side_effect=FileNotFoundError(
                "Template not registered"
            )
        ), patch.object(
            rp,
            "prepare_windows_test_vm"
        ) as prepare:

            with self.assertRaises(FileNotFoundError):

                self.prepare(sink)

        prepare.assert_not_called()
        sink.assert_not_called()


if __name__ == "__main__":
    unittest.main()
