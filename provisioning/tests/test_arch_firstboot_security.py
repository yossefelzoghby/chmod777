import stat
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from provisioning.linux import guest_firstboot


class ArchFirstbootSecurityTests(unittest.TestCase):

    SETTINGS = {
        "usepam": "yes",
        "permitrootlogin": "no",
        "passwordauthentication": "no",
        "kbdinteractiveauthentication": "no",
        "permitemptypasswords": "no",
        "pubkeyauthentication": "yes",
        "authorizedkeysfile": ".ssh/authorized_keys",
        "authorizedkeyscommand": "none",
        "authenticationmethods": "publickey",
    }

    def configure(self, root, settings):
        ssh = root / "etc/ssh"
        ssh.mkdir(parents=True)

        (root / "run").mkdir()

        old_key = ssh / "ssh_host_ed25519_key"
        old_key.write_text("temporary test key")

        effective = "\\n".join(
            f"{key} {value}"
            for key, value in settings.items()
        ).replace("\\n", "\n")

        def fake_command(*arguments):
            return SimpleNamespace(stdout=effective)

        with patch.object(
            guest_firstboot,
            "Path",
            side_effect=lambda value:
                root / str(value).lstrip("/")
        ), patch.object(
            guest_firstboot,
            "run_command",
            side_effect=fake_command
        ) as commands:

            guest_firstboot.configure_ssh_security()

        return ssh, old_key, commands

    def test_secure_ssh_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            ssh, old_key, commands = self.configure(
                root, self.SETTINGS
            )

            config = ssh / "sshd_config.d/00-chmod777-security.conf"

            text = config.read_text().lower()

            for key, value in self.SETTINGS.items():
                self.assertIn(
                    f"{key} {value}",
                    text.splitlines()
                )

            self.assertEqual(
                stat.S_IMODE(config.stat().st_mode),
                0o644
            )

            self.assertFalse(old_key.exists())

            commands.assert_any_call(
                "ssh-keygen", "-A"
            )

    def test_disabled_pam_rejected(self):
        settings = dict(self.SETTINGS)
        settings["usepam"] = "no"

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                self.configure(Path(directory), settings)

    def test_password_authentication_rejected(self):
        settings = dict(self.SETTINGS)
        settings["passwordauthentication"] = "yes"

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                self.configure(Path(directory), settings)

    def test_root_login_rejected(self):
        settings = dict(self.SETTINGS)
        settings["permitrootlogin"] = "yes"

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                self.configure(Path(directory), settings)


    def test_fresh_arch_keyring_initialized(self):
        with tempfile.TemporaryDirectory() as directory:
            keyring = Path(directory) / "gnupg"

            with patch.object(
                guest_firstboot,
                "Path",
                return_value=keyring
            ), patch.object(
                guest_firstboot,
                "run_command"
            ) as commands:

                guest_firstboot.configure_arch_package_keyring()

            commands.assert_any_call(
                "pacman-key", "--init", timeout=120
            )

            commands.assert_any_call(
                "pacman-key", "--populate", "archlinux",
                timeout=120
            )

            self.assertEqual(commands.call_count, 2)

    def test_existing_arch_keyring_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            keyring = Path(directory) / "gnupg"
            keyring.mkdir()

            with patch.object(
                guest_firstboot,
                "Path",
                return_value=keyring
            ), patch.object(
                guest_firstboot,
                "run_command"
            ) as commands:

                with self.assertRaises(RuntimeError):
                    guest_firstboot.configure_arch_package_keyring()

                commands.assert_not_called()


    def test_openssh_10_6_mixed_case_output(self):
        settings = {
            key: self.SETTINGS[key.lower()]
            for key in (
                "UsePAM",
                "PermitRootLogin",
                "PasswordAuthentication",
                "KbdInteractiveAuthentication",
                "PermitEmptyPasswords",
                "PubkeyAuthentication",
                "AuthorizedKeysFile",
                "AuthorizedKeysCommand",
                "AuthenticationMethods",
            )
        }

        with tempfile.TemporaryDirectory() as directory:
            self.configure(Path(directory), settings)

    def test_external_authorized_keys_command_rejected(self):
        settings = dict(self.SETTINGS)

        settings["authorizedkeyscommand"] = (
            "/usr/bin/userdbctl ssh-authorized-keys %u"
        )

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                self.configure(Path(directory), settings)


if __name__ == "__main__":
    unittest.main()
