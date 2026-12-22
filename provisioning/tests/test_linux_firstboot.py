
import json
import subprocess
import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from provisioning.linux import firstboot
from provisioning.linux import guest_firstboot
from provisioning import seed_manager
from provisioning import provisioning_manager


class LinuxFirstbootTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()

        key = Path(cls.directory.name) / "test_key"

        subprocess.run(
            [
                "ssh-keygen",
                "-q",
                "-t", "ed25519",
                "-N", "",
                "-f", str(key)
            ],
            check=True,
            capture_output=True
        )

        cls.public_key = key.with_suffix(".pub").read_text().strip()

        cls.password_hash = "$6$testsalt$" + ("A" * 86)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def generate_config(
        self,
        os_id="linux-mint",
        password_hash=None,
        username="tenant1"
    ):
        return firstboot.generate_firstboot_config(
            vm_id=str(uuid.uuid4()),
            os_id=os_id,
            hostname="test-clone",
            username=username,
            ssh_public_key=self.public_key,
            desktop_password_hash=password_hash
        )

    def test_mint_accepts_desktop_password(self):
        config = self.generate_config(
            password_hash=self.password_hash
        )

        self.assertEqual(
            config["desktop_password_hash"],
            self.password_hash
        )

    def test_password_is_optional(self):
        config = self.generate_config()

        self.assertNotIn(
            "desktop_password_hash",
            config
        )

    def test_plaintext_password_rejected(self):
        with self.assertRaises(ValueError):
            self.generate_config(
                password_hash="PlaintextPassword123"
            )

    def test_arch_password_rejected(self):
        with self.assertRaises(ValueError):
            self.generate_config(
                os_id="arch-linux",
                password_hash=self.password_hash
            )

    def test_arch_without_password_supported(self):
        config = self.generate_config(
            os_id="arch-linux"
        )

        self.assertEqual(
            config["os_id"],
            "arch-linux"
        )

    def test_ssh_password_authentication_disabled(self):
        config = self.generate_config(
            password_hash=self.password_hash
        )

        self.assertTrue(
            config["security"]["disable_password_authentication"]
        )

    def test_root_login_disabled(self):
        config = self.generate_config()

        self.assertTrue(
            config["security"]["disable_root_login"]
        )

    def test_guest_accepts_valid_password_hash(self):
        config = self.generate_config(
            password_hash=self.password_hash
        )

        result = guest_firstboot.validate_config(config)

        self.assertEqual(
            result[3],
            self.password_hash
        )

    def test_guest_rejects_invalid_password_hash(self):
        config = self.generate_config()

        config["desktop_password_hash"] = "invalid"

        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_guest_rejects_template_admin(self):
        config = self.generate_config()

        config["username"] = "templateadmin"

        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_guest_rejects_root(self):
        config = self.generate_config()

        config["username"] = "root"

        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_guest_rejects_arch_password(self):
        config = self.generate_config(
            os_id="arch-linux"
        )

        config["desktop_password_hash"] = self.password_hash

        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_mint_password_capability(self):
        self.assertTrue(
            seed_manager.supports_desktop_password(
                "linux-mint"
            )
        )

    def test_unsupported_password_capabilities(self):
        for os_id in (
            "arch-linux",
            "freebsd",
            "bedrock-linux"
        ):
            with self.subTest(os_id=os_id):
                self.assertFalse(
                    seed_manager.supports_desktop_password(
                        os_id
                    )
                )

    @patch("provisioning.seed_manager.create_firstboot_seed")
    def test_seed_manager_forwards_password_hash(self, mocked):
        mocked.return_value = {
            "seed_path": "/tmp/test-seed.iso"
        }

        result = seed_manager.create_provisioning_seed(
            vm_id=str(uuid.uuid4()),
            os_id="linux-mint",
            hostname="mint-clone",
            username="tenant1",
            ssh_public_key=self.public_key,
            desktop_password_hash=self.password_hash
        )

        self.assertEqual(
            mocked.call_args.kwargs["desktop_password_hash"],
            self.password_hash
        )

        self.assertNotIn(
            "desktop_password_hash",
            result
        )

        self.assertFalse(
            result["approved_for_deployment"]
        )

    def test_production_remains_disabled(self):
        status = provisioning_manager.get_provisioning_status()

        self.assertFalse(
            status["production_ready"]
        )

        self.assertEqual(
            status["available_templates"],
            0
        )


if __name__ == "__main__":
    unittest.main()
