import json
import stat
import subprocess
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import template_registry as registry
from provisioning import template_manager as tm

from provisioning.catalog_manager import get_template
from provisioning.image_manager import calculate_sha256


class TestTemplateRegistry(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.templates = self.root / "templates"
        self.registry_dir = self.root / "registry"

        self.templates.mkdir(mode=0o700)

        self.master = self.templates / "ubuntu.qcow2"

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                str(self.master),
                "30G"
            ],
            check=True,
            capture_output=True
        )

        self.master.chmod(0o400)

        self.checksum = calculate_sha256(self.master)

        self.metadata = get_template("ubuntu")

        self.metadata["template_sha256"] = self.checksum

        def isolated_catalog(os_id):

            if os_id == "ubuntu":
                return self.metadata.copy()

            return get_template(os_id)

        patches = [
            patch.object(
                registry,
                "REGISTRY_DIR",
                self.registry_dir
            ),
            patch.object(
                registry,
                "initialize_storage"
            ),
            patch.object(
                tm,
                "initialize_storage"
            ),
            patch.object(
                tm,
                "TEMPLATES_DIR",
                self.templates
            ),
            patch.object(
                registry,
                "get_template",
                side_effect=isolated_catalog
            )
        ]

        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_valid_registration(self):

        record = registry.register_template("ubuntu")

        self.assertTrue(record["integrity_verified"])
        self.assertTrue(record["read_only"])

        self.assertEqual(
            record["sha256"],
            self.checksum
        )

        self.assertFalse(
            record["approved_for_deployment"]
        )

    def test_registered_template_loading(self):

        original = registry.register_template("ubuntu")

        loaded = registry.load_registered_template("ubuntu")

        self.assertEqual(original, loaded)

    def test_registry_permissions(self):

        registry.register_template("ubuntu")

        record = self.registry_dir / "ubuntu.json"

        self.assertEqual(
            stat.S_IMODE(record.stat().st_mode),
            0o400
        )

        self.assertEqual(
            stat.S_IMODE(self.registry_dir.stat().st_mode),
            0o700
        )

    def test_duplicate_registration_rejected(self):

        registry.register_template("ubuntu")

        with self.assertRaises(FileExistsError):

            registry.register_template("ubuntu")

    def test_unknown_os_rejected(self):

        with self.assertRaises(ValueError):

            registry.register_template("unknown-os")

    def test_deferred_os_rejected(self):

        with self.assertRaises(ValueError):

            registry.register_template("windows-server-2022-core")

    def test_missing_master_rejected(self):

        self.master.unlink()

        with self.assertRaises(FileNotFoundError):

            registry.register_template("ubuntu")

    def test_invalid_checksum_rejected(self):

        self.metadata["template_sha256"] = "0" * 64

        with self.assertRaises(ValueError):

            registry.register_template("ubuntu")

    def test_writable_master_rejected(self):

        self.master.chmod(0o600)

        with self.assertRaises(ValueError):

            registry.register_template("ubuntu")

    def test_symbolic_master_rejected(self):

        original = self.templates / "original.qcow2"

        self.master.rename(original)

        self.master.symlink_to(original)

        with self.assertRaises(ValueError):

            registry.register_template("ubuntu")

    def test_master_backing_file_rejected(self):

        original = self.templates / "original.qcow2"

        self.master.rename(original)

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                "-F", "qcow2",
                "-b", str(original),
                str(self.master)
            ],
            check=True,
            capture_output=True
        )

        self.master.chmod(0o400)

        with self.assertRaises(ValueError):

            registry.register_template("ubuntu")

    def test_unregistered_template_rejected(self):

        with self.assertRaises(FileNotFoundError):

            registry.load_registered_template("ubuntu")

    def test_registry_tampering_detected(self):

        registry.register_template("ubuntu")

        path = self.registry_dir / "ubuntu.json"

        record = json.loads(path.read_text())

        record["sha256"] = "0" * 64

        path.chmod(0o600)
        path.write_text(json.dumps(record))
        path.chmod(0o400)

        with self.assertRaises(ValueError):

            registry.load_registered_template("ubuntu")

    def test_production_approval_tampering_rejected(self):

        registry.register_template("ubuntu")

        path = self.registry_dir / "ubuntu.json"

        record = json.loads(path.read_text())

        record["approved_for_deployment"] = True

        path.chmod(0o600)
        path.write_text(json.dumps(record))
        path.chmod(0o400)

        with self.assertRaises(ValueError):

            registry.load_registered_template("ubuntu")

    def test_master_checksum_unchanged(self):

        registry.register_template("ubuntu")

        registry.load_registered_template("ubuntu")

        self.assertEqual(
            calculate_sha256(self.master),
            self.checksum
        )

    def test_registry_status(self):

        registry.register_template("ubuntu")

        status = registry.get_registry_status()

        self.assertEqual(
            status["registered_count"], 1
        )

        self.assertFalse(status["production_ready"])


if __name__ == "__main__":
    unittest.main()
