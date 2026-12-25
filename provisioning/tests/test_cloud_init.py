
import json
import uuid
import tempfile
import subprocess
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning.cloud_init import generator as gen


class TestCloudInit(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.vm_id = str(uuid.uuid4())

        key = self.root / "test_key"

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

        self.public_key = (
            key.with_suffix(".pub")
            .read_text()
            .strip()
        )

        patcher = patch.object(
            gen,
            "CLOUD_INIT_DIR",
            self.root / "cloud_init"
        )

        patcher.start()
        self.addCleanup(patcher.stop)

    def generate(self):
        return gen.generate_cloud_init(
            self.vm_id,
            "ubuntu-test",
            "tenantuser",
            self.public_key
        )

    def create_seed(self):
        return gen.create_seed_iso(
            self.vm_id,
            "ubuntu-test",
            "tenantuser",
            self.public_key
        )

    def test_valid_hostname(self):
        self.assertEqual(
            gen.validate_hostname("Ubuntu-Test"),
            "ubuntu-test"
        )

    def test_invalid_hostname(self):
        with self.assertRaises(ValueError):
            gen.validate_hostname("../../unsafe")

    def test_valid_username(self):
        self.assertEqual(
            gen.validate_username("tenantuser"),
            "tenantuser"
        )

    def test_reserved_username(self):
        with self.assertRaises(ValueError):
            gen.validate_username("root")

    def test_invalid_username(self):
        with self.assertRaises(ValueError):
            gen.validate_username("invalid user")

    def test_valid_ssh_key(self):
        result = gen.validate_ssh_key(self.public_key)

        self.assertTrue(result.startswith("ssh-ed25519"))

    def test_invalid_ssh_key(self):
        with self.assertRaises(ValueError):
            gen.validate_ssh_key("invalid-key")

    def test_ssh_key_injection(self):
        with self.assertRaises(ValueError):
            gen.validate_ssh_key(
                self.public_key + "\ninvalid"
            )

    def test_cloud_config_generation(self):
        config = self.generate()

        self.assertTrue(
            config["user_data"].startswith("#cloud-config")
        )

    def test_instance_identity(self):
        config = self.generate()
        metadata = json.loads(config["meta_data"])

        self.assertEqual(
            metadata["instance-id"],
            self.vm_id
        )

    def test_unique_instance_identities(self):
        first = self.generate()

        second = gen.generate_cloud_init(
            str(uuid.uuid4()),
            "ubuntu-second",
            "tenantuser",
            self.public_key
        )

        self.assertNotEqual(
            json.loads(first["meta_data"])["instance-id"],
            json.loads(second["meta_data"])["instance-id"]
        )

    def test_root_login_disabled(self):
        config = self.generate()
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertTrue(data["disable_root"])

    def test_password_authentication_disabled(self):
        config = self.generate()
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertFalse(data["ssh_pwauth"])
        self.assertTrue(data["users"][0]["lock_passwd"])

    def test_host_key_regeneration(self):
        config = self.generate()
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertTrue(data["ssh_deletekeys"])
        self.assertIn("ed25519", data["ssh_genkeytypes"])

    def test_seed_creation(self):
        result = self.create_seed()

        self.assertTrue(
            Path(result["seed_path"]).is_file()
        )

    def test_seed_permissions(self):
        result = self.create_seed()

        permissions = (
            Path(result["seed_path"]).stat().st_mode
            & 0o777
        )

        self.assertEqual(permissions, 0o600)

    def test_duplicate_seed(self):
        self.create_seed()

        with self.assertRaises(FileExistsError):
            self.create_seed()

    def test_invalid_vm_id(self):
        with self.assertRaises(ValueError):
            gen.generate_cloud_init(
                "../../unsafe",
                "ubuntu-test",
                "tenantuser",
                self.public_key
            )


if __name__ == "__main__":
    unittest.main()
