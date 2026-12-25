import copy
import subprocess
import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from provisioning.bedrock.firstboot import generate_bedrock_config
from provisioning.linux import guest_firstboot


class BedrockFirstbootTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        key = Path(cls.directory.name) / "test_key"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519",
             "-N", "", "-f", str(key)],
            check=True
        )
        cls.public_key = key.with_suffix(".pub").read_text().strip()

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def config(self):
        return generate_bedrock_config(
            str(uuid.uuid4()),
            "bedrock-test",
            "tenant1",
            self.public_key
        )

    def test_valid_config(self):
        result = guest_firstboot.validate_config(self.config())
        self.assertEqual(result[0], "bedrock-test")
        self.assertEqual(result[1], "tenant1")

    def test_preconverted_template(self):
        self.assertIs(
            self.config()["bedrock"]["conversion_required"], False
        )

    def test_conversion_required_rejected(self):
        config = self.config()
        config["bedrock"]["conversion_required"] = True
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_missing_bedrock_configuration(self):
        config = self.config()
        del config["bedrock"]
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_unsafe_security_rejected(self):
        config = self.config()
        for setting in config["security"]:
            with self.subTest(setting=setting):
                invalid = copy.deepcopy(config)
                invalid["security"][setting] = False
                with self.assertRaises(ValueError):
                    guest_firstboot.validate_config(invalid)

    def test_wrong_base_distribution(self):
        config = self.config()
        config["bedrock"]["base_distribution"] = "arch"
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_wrong_init_system(self):
        config = self.config()
        config["bedrock"]["init_system"] = "openrc"
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_invalid_network(self):
        config = self.config()
        config["network"]["method"] = "static"
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_boolean_schema_rejected(self):
        config = self.config()
        config["schema_version"] = True
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    def test_password_accepted(self):
        config = self.config()
        config["desktop_password_hash"] = "$6$salt$" + "A" * 86
        self.assertEqual(guest_firstboot.validate_config(config)[3],config["desktop_password_hash"])
        config["desktop_password_hash"]="not-a-hash"
        with self.assertRaises(ValueError):
            guest_firstboot.validate_config(config)

    @patch.object(guest_firstboot, "run_command")
    def test_non_bedrock_guest_rejected(self, run):
        run.return_value.stdout = "Debian GNU/Linux"
        with self.assertRaises(RuntimeError):
            guest_firstboot.verify_bedrock_guest()

    @patch.object(guest_firstboot, "run_command")
    def test_disabled_stratum_rejected(self, run):
        run.side_effect = [
            subprocess.CompletedProcess(
                [], 0, "Bedrock Linux 0.7.31 Poki\n"
            ),
            subprocess.CompletedProcess(
                [], 0, "bedrock: enabled\ndebian: disabled\n"
            )
        ]
        with patch.object(
            guest_firstboot.time, "monotonic",
            side_effect=[0, 61]
        ):
            with self.assertRaisesRegex(
                RuntimeError, "Required Bedrock strata"
            ):
                guest_firstboot.verify_bedrock_guest()

    @patch.object(guest_firstboot, "run_command")
    def test_delayed_stratum_readiness(self, run):
        run.side_effect = [
            subprocess.CompletedProcess(
                [], 0, "Bedrock Linux 0.7.31 Poki"
            ),
            subprocess.CompletedProcess(
                [], 0, "bedrock: enabled\ndebian: disabled"
            ),
            subprocess.CompletedProcess(
                [], 0, "bedrock: enabled\ndebian: enabled"
            ),
            subprocess.CompletedProcess([], 0, "systemd")
        ]

        with patch.object(
            guest_firstboot.time, "monotonic",
            side_effect=[0, 1]
        ), patch.object(
            guest_firstboot.time, "sleep"
        ) as sleep, patch.object(
            Path, "read_text", return_value="a" * 32
        ):
            guest_firstboot.verify_bedrock_guest()
            sleep.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
