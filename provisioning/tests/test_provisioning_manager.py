
import uuid
import tempfile
import subprocess
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import provisioning_manager as pm


class TestProvisioningManager(unittest.TestCase):

    def setUp(self):
        self.vm_id = str(uuid.uuid4())
        self.owner_id = str(uuid.uuid4())

        self.context = {
            "owner_id": self.owner_id,
            "resources": {
                "vcpu": 2,
                "ram_mib": 4096,
                "disk_gib": 30
            }
        }

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        key = Path(self.temp.name) / "test_key"

        subprocess.run(
            [
                "ssh-keygen",
                "-t", "ed25519",
                "-f", str(key),
                "-N", "",
                "-q"
            ],
            check=True
        )

        self.identity = {
            "hostname": "ubuntu-test",
            "username": "tenantuser",
            "ssh_public_key": (
                key.with_suffix(".pub")
                .read_text()
                .strip()
            )
        }

    def test_total_templates(self):
        status = pm.get_provisioning_status()
        self.assertEqual(status["total_templates"], 13)

    def test_available_templates(self):
        status = pm.get_provisioning_status()
        self.assertEqual(status["available_templates"], 0)

    def test_unavailable_templates(self):
        status = pm.get_provisioning_status()
        self.assertEqual(status["unavailable_templates"], 13)

    def test_production_not_ready(self):
        status = pm.get_provisioning_status()
        self.assertFalse(status["production_ready"])

    def test_valid_owner(self):
        result = pm.validate_trusted_context(self.context)
        self.assertEqual(result, self.owner_id)

    def test_invalid_owner(self):
        with self.assertRaises(ValueError):
            pm.validate_trusted_context({
                "owner_id": "invalid"
            })

    def test_missing_owner(self):
        with self.assertRaises(ValueError):
            pm.validate_trusted_context({})

    def test_invalid_context(self):
        with self.assertRaises(ValueError):
            pm.validate_trusted_context(None)

    def test_invalid_vm_id(self):
        with self.assertRaises(ValueError):
            pm.prepare_instance(
                "../../unsafe",
                "ubuntu",
                self.identity,
                self.context
            )

    def test_unknown_os(self):
        with self.assertRaises(ValueError):
            pm.prepare_instance(
                self.vm_id,
                "invalid-os",
                self.identity,
                self.context
            )

    def test_unavailable_template(self):
        result = pm.prepare_instance(
            self.vm_id,
            "ubuntu",
            self.identity,
            self.context
        )

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(
            result["error_code"],
            "TEMPLATE_UNAVAILABLE"
        )

    def test_invalid_resources(self):
        self.context["resources"]["ram_mib"] = 512

        result = pm.prepare_instance(
            self.vm_id,
            "ubuntu",
            self.identity,
            self.context
        )

        self.assertEqual(
            result["error_code"],
            "INVALID_RESOURCES"
        )

    def test_missing_resources(self):
        del self.context["resources"]

        with self.assertRaises(ValueError):
            pm.prepare_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                self.context
            )

    def test_valid_identity(self):
        result = pm.validate_identity(self.identity)

        self.assertEqual(
            result["hostname"],
            "ubuntu-test"
        )

        self.assertEqual(
            result["username"],
            "tenantuser"
        )

    def test_invalid_hostname(self):
        self.identity["hostname"] = "../../unsafe"

        with self.assertRaises(ValueError):
            pm.validate_identity(self.identity)

    def test_invalid_username(self):
        self.identity["username"] = "root"

        with self.assertRaises(ValueError):
            pm.validate_identity(self.identity)

    def test_invalid_ssh_key(self):
        self.identity["ssh_public_key"] = "invalid-key"

        with self.assertRaises(ValueError):
            pm.validate_identity(self.identity)

    def test_mock_available_template(self):
        with patch.object(
            pm, "is_available", return_value=True
        ):
            result = pm.prepare_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                self.context
            )

        self.assertEqual(result["status"], "validated")
        self.assertEqual(result["owner_id"], self.owner_id)
        self.assertFalse(result["approved_for_deployment"])

    def test_unsupported_provisioning_method(self):
        with patch.object(
            pm, "is_available", return_value=True
        ):
            result = pm.prepare_instance(
                self.vm_id,
                "linux-mint",
                self.identity,
                self.context
            )

        self.assertEqual(
            result["error_code"],
            "PROVISIONING_NOT_IMPLEMENTED"
        )


if __name__ == "__main__":
    unittest.main()
