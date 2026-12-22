import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET

from pathlib import Path
from unittest.mock import patch

from provisioning.windows import manager
from provisioning.windows.identity import (
    validate_computer_name,
    validate_windows_username
)
from provisioning.windows.unattend import generate_unattend_xml
from provisioning.windows.offline import (
    sync_file,
    publish_file,
    inject_windows_answer
)


class WindowsFirstbootTests(unittest.TestCase):

    def config(self):
        return generate_unattend_xml(
            str(uuid.uuid4()),
            "windows-10",
            "WIN10-TEST",
            "tenanttest"
        )

    def test_computer_name(self):
        self.assertEqual(
            validate_computer_name("win10-test"),
            "WIN10-TEST"
        )

    def test_invalid_computer_name(self):
        with self.assertRaises(ValueError):
            validate_computer_name("invalid/name")

    def test_reserved_username(self):
        with self.assertRaises(ValueError):
            validate_windows_username("Administrator")

    def test_unique_passwords(self):
        self.assertNotEqual(
            self.config()["password"],
            self.config()["password"]
        )

    def test_unattend_configuration(self):
        config = self.config()
        root = ET.fromstring(config["xml_content"])
        ns = {"u": "urn:schemas-microsoft-com:unattend"}

        expected = {
            "ComputerName": "WIN10-TEST",
            "HideOnlineAccountScreens": "true",
            "HideWirelessSetupInOOBE": "true",
            "Group": "Users",
            "Name": "tenanttest",
            "Value": config["password"]
        }

        for key, value in expected.items():
            self.assertEqual(
                root.find(f".//u:{key}", ns).text,
                value
            )

        self.assertIsNone(root.find(".//u:AutoLogon", ns))

    def test_empty_artifact_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty"
            path.touch(mode=0o600)

            with self.assertRaises(ValueError):
                sync_file(path)

    def test_artifact_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            destination = Path(directory) / "destination"

            source.write_bytes(b"verified")
            source.chmod(0o600)

            publish_file(source, destination, 8)

            self.assertEqual(
                destination.read_bytes(), b"verified"
            )

            with self.assertRaises(FileExistsError):
                publish_file(source, destination)

    def test_invalid_instance_path(self):
        with patch(
            "provisioning.windows.offline.get_instance_path",
            return_value=Path("/expected-instance.qcow2")
        ), patch(
            "provisioning.windows.offline.get_template_path",
            return_value=Path("/master.qcow2")
        ):
            with self.assertRaises(ValueError):
                inject_windows_answer(
                    str(uuid.uuid4()),
                    "/master.qcow2",
                    "test"
                )

    @patch.object(manager, "create_windows_seed")
    @patch.object(manager, "inject_windows_answer")
    @patch.object(manager, "prepare_windows_tpm")
    @patch.object(manager, "prepare_windows_firmware")
    def test_offline_manager(
        self, firmware, tpm, inject, seed
    ):
        firmware.return_value = {
            "firmware_code": "/firmware.fd",
            "nvram_path": "/vars.fd",
            "secure_boot": False
        }

        tpm.return_value = {
            "tpm_required": False,
            "state_path": None
        }

        result = manager.prepare_windows_instance(
            str(uuid.uuid4()),
            "windows-10",
            "WIN10-TEST",
            "tenanttest",
            disk_path="/instance.qcow2"
        )

        inject.assert_called_once()
        seed.assert_not_called()

        self.assertIsNone(result["seed_path"])
        self.assertFalse(result["approved_for_deployment"])


if __name__ == "__main__":
    unittest.main()
