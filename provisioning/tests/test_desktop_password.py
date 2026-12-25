
import json
import secrets
import subprocess
import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from provisioning.cloud_init import generator as gen
from provisioning import seed_manager
from provisioning import provisioning_manager


class TestDesktopPassword(unittest.TestCase):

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

        self.public_key = key.with_suffix(".pub").read_text().strip()

        self.password = secrets.token_urlsafe(24)

        self.password_hash = subprocess.check_output(
            ["openssl", "passwd", "-6", "-stdin"],
            input=self.password + "\n",
            text=True
        ).strip()

        self.identity = {
            "hostname": "ubuntu-test",
            "username": "tenantuser",
            "ssh_public_key": self.public_key,
            "desktop_password_hash": self.password_hash
        }

        patcher = patch.object(
            gen,
            "CLOUD_INIT_DIR",
            self.root / "cloud_init"
        )

        patcher.start()
        self.addCleanup(patcher.stop)

    def generate(self, password_hash=None):
        return gen.generate_cloud_init(
            self.vm_id,
            "ubuntu-test",
            "tenantuser",
            self.public_key,
            desktop_password_hash=password_hash
        )

    def test_valid_password_hash(self):
        self.assertEqual(
            gen.validate_desktop_password_hash(
                self.password_hash
            ),
            self.password_hash
        )

    def test_plaintext_password_rejected(self):
        with self.assertRaises(ValueError):
            gen.validate_desktop_password_hash(
                self.password
            )

    def test_invalid_hash_rejected(self):
        with self.assertRaises(ValueError):
            gen.validate_desktop_password_hash(
                "$6$invalid"
            )

    def test_invalid_hash_type(self):
        with self.assertRaises(ValueError):
            gen.validate_desktop_password_hash(12345)

    def test_hash_injection_rejected(self):
        with self.assertRaises(ValueError):
            gen.validate_desktop_password_hash(
                self.password_hash + "\ninvalid"
            )

    def test_optional_password_hash(self):
        self.assertIsNone(
            gen.validate_desktop_password_hash(None)
        )

    def test_default_account_locked(self):
        config = self.generate()
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertTrue(data["users"][0]["lock_passwd"])

        self.assertNotIn(
            "hashed_passwd",
            data["users"][0]
        )

    def test_desktop_account_unlocked(self):
        config = self.generate(self.password_hash)
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertFalse(data["users"][0]["lock_passwd"])

    def test_password_hash_injection(self):
        config = self.generate(self.password_hash)
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertEqual(
            data["users"][0]["hashed_passwd"],
            self.password_hash
        )

    def test_plaintext_not_in_cloud_config(self):
        config = self.generate(self.password_hash)

        self.assertNotIn(
            self.password,
            config["user_data"]
        )

    def test_ssh_password_login_disabled(self):
        config = self.generate(self.password_hash)
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertFalse(data["ssh_pwauth"])

    def test_root_login_disabled(self):
        config = self.generate(self.password_hash)
        data = json.loads(
            config["user_data"].split("\n", 1)[1]
        )

        self.assertTrue(data["disable_root"])

    def test_desktop_seed_creation(self):
        result = gen.create_seed_iso(
            self.vm_id,
            "ubuntu-test",
            "tenantuser",
            self.public_key,
            desktop_password_hash=self.password_hash
        )

        path = Path(result["seed_path"])

        self.assertTrue(path.is_file())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

        self.assertNotIn(
            "desktop_password_hash",
            result
        )

    def test_seed_manager_forwarding(self):
        with patch.object(
            seed_manager,
            "create_seed_iso",
            return_value={"seed_path": "/test/seed.iso"}
        ) as mocked:

            result = seed_manager.create_provisioning_seed(
                self.vm_id,
                "ubuntu",
                "ubuntu-test",
                "tenantuser",
                self.public_key,
                desktop_password_hash=self.password_hash
            )

            self.assertEqual(
                mocked.call_args.kwargs["desktop_password_hash"],
                self.password_hash
            )

            self.assertFalse(
                result["approved_for_deployment"]
            )

    def test_unsupported_method_rejected(self):
        with self.assertRaises(ValueError):
            seed_manager.create_provisioning_seed(
                self.vm_id,
                "windows-11",
                "windows-test",
                "tenantuser",
                self.public_key,
                desktop_password_hash=self.password_hash
            )

    def test_identity_validation(self):
        result = provisioning_manager.validate_identity(
            self.identity
        )

        self.assertEqual(
            result["desktop_password_hash"],
            self.password_hash
        )

    def test_invalid_identity_password(self):
        identity = self.identity.copy()

        identity["desktop_password_hash"] = self.password

        with self.assertRaises(ValueError):
            provisioning_manager.validate_identity(identity)

    def test_provisioning_manager_forwarding(self):
        context = {
            "owner_id": str(uuid.uuid4()),
            "resources": {
                "vcpu": 2,
                "ram_mib": 4096,
                "disk_gib": 30
            }
        }

        with patch.object(
            provisioning_manager,
            "create_instance_disk",
            return_value={"disk_path": "/test/disk.qcow2"}
        ), patch.object(
            provisioning_manager,
            "create_provisioning_seed",
            return_value={"seed_path": "/test/seed.iso"}
        ) as mocked:

            result = provisioning_manager.prepare_test_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                context,
                "a" * 64
            )

            self.assertEqual(
                mocked.call_args.kwargs["desktop_password_hash"],
                self.password_hash
            )

            self.assertNotIn(
                "desktop_password_hash",
                result
            )

            self.assertTrue(result["test_only"])

            self.assertFalse(
                result["approved_for_deployment"]
            )


if __name__ == "__main__":
    unittest.main()
