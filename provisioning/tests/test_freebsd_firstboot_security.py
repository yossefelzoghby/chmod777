import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from provisioning.freebsd import guest_firstboot as guest
from provisioning.freebsd import seed


class FreeBSDFirstbootSecurityTests(unittest.TestCase):

    def test_home_parent_traversal_before_user_creation(self):
        parent = MagicMock()
        parent.is_symlink.return_value = False
        parent.is_dir.return_value = True
        parent.stat.return_value.st_uid = 0

        home = MagicMock()
        home.is_dir.return_value = True
        home.is_symlink.return_value = False
        home.stat.return_value = SimpleNamespace(
            st_uid=1001,
            st_gid=1001
        )

        account = SimpleNamespace(
            pw_uid=1001,
            pw_gid=1001,
            pw_dir="/home/clouduser"
        )

        def check_useradd(*args):
            parent.chmod.assert_called_once_with(0o711)

        with (
            patch.object(guest, "Path", side_effect=[parent, home]),
            patch.object(
                guest.pwd, "getpwnam",
                side_effect=[KeyError, account]
            ),
            patch.object(
                guest, "run_command",
                side_effect=check_useradd
            ),
            patch.object(
                guest.os, "getgrouplist",
                return_value=[1001]
            ),
            patch.object(
                guest.grp, "getgrgid",
                return_value=SimpleNamespace(gr_name="clouduser")
            ),
            patch.object(guest.os, "chown")
        ):
            guest.configure_user("clouduser", "ssh-ed25519 test")

        parent.chmod.assert_called_once_with(0o711)
        home.chmod.assert_called_once_with(0o700)

    def test_home_symlink_rejected(self):
        parent = MagicMock()
        parent.is_symlink.return_value = True

        with (
            patch.object(guest, "Path", return_value=parent),
            patch.object(
                guest.pwd, "getpwnam", side_effect=KeyError
            ),
            patch.object(guest, "run_command") as run
        ):
            with self.assertRaises(RuntimeError):
                guest.configure_user("clouduser", "test")

            run.assert_not_called()

    def test_boolean_schema_rejected(self):
        with self.assertRaises(ValueError):
            guest.validate_config({"schema_version": True})

    def test_existing_account_rejected(self):
        with (
            patch.object(guest.pwd, "getpwnam"),
            patch.object(guest, "run_command") as run
        ):
            with self.assertRaises(ValueError):
                guest.configure_user("clouduser", "test")

            run.assert_not_called()

    def test_seed_private_permissions(self):

        with tempfile.TemporaryDirectory() as directory:

            root = Path(directory)

            def fake_genisoimage(arguments, **kwargs):
                config = Path(arguments[-1])

                self.assertEqual(
                    config.stat().st_mode & 0o777,
                    0o600
                )

                output = Path(
                    arguments[arguments.index("-o") + 1]
                )

                output.write_bytes(b"test-iso")

            with (
                patch.object(seed, "FREEBSD_SEED_DIR", root),
                patch.object(seed, "initialize_freebsd_storage"),
                patch.object(
                    seed, "generate_freebsd_config",
                    return_value={"schema_version": 1}
                ),
                patch.object(
                    seed.subprocess, "run",
                    side_effect=fake_genisoimage
                )
            ):
                result = seed.create_freebsd_seed(
                    "test-id",
                    "test-host",
                    "clouduser",
                    "test-key"
                )

            self.assertFalse(
                result["approved_for_deployment"]
            )

            self.assertEqual(
                Path(result["seed_path"]).stat().st_mode & 0o777,
                0o600
            )


if __name__ == "__main__":
    unittest.main()
