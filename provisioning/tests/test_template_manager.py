
import uuid
import tempfile
import subprocess
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import template_manager as tm
from provisioning.image_manager import calculate_sha256


class TestTemplateManager(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.templates = self.root / "templates"
        self.instances = self.root / "instances"

        self.templates.mkdir()
        self.instances.mkdir()

        for name, path in {
            "TEMPLATES_DIR": self.templates,
            "INSTANCES_DIR": self.instances
        }.items():
            patcher = patch.object(tm, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.base = self.templates / "ubuntu.qcow2"

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                str(self.base), "30G"
            ],
            capture_output=True,
            check=True
        )

        self.base.chmod(0o400)
        self.checksum = calculate_sha256(self.base)

    def create_instance(self, vm_id=None, disk_gib=30):
        return tm.create_instance_disk(
            vm_id or str(uuid.uuid4()),
            "ubuntu",
            self.checksum,
            disk_gib
        )

    def test_template_path(self):
        self.assertEqual(
            tm.get_template_path("ubuntu"),
            self.base
        )

    def test_unknown_os(self):
        with self.assertRaises(ValueError):
            tm.get_template_path("invalid-os")

    def test_missing_template(self):
        with self.assertRaises(FileNotFoundError):
            tm.validate_template_disk("debian")

    def test_template_format(self):
        info = tm.validate_template_disk("ubuntu")
        self.assertEqual(info["format"], "qcow2")

    def test_template_size(self):
        info = tm.validate_template_disk("ubuntu")

        self.assertEqual(
            info["virtual-size"],
            30 * 1024 ** 3
        )

    def test_valid_checksum(self):
        result = tm.verify_template(
            "ubuntu", self.checksum
        )

        self.assertTrue(result["integrity_verified"])
        self.assertTrue(result["disk_validation_passed"])

    def test_invalid_checksum(self):
        result = tm.verify_template(
            "ubuntu", "0" * 64
        )

        self.assertFalse(result["integrity_verified"])

    def test_invalid_checksum_format(self):
        with self.assertRaises(ValueError):
            tm.verify_template("ubuntu", "invalid")

    def test_writable_template(self):
        self.base.chmod(0o600)

        result = tm.verify_template(
            "ubuntu", self.checksum
        )

        self.assertFalse(result["disk_validation_passed"])

    def test_unapproved_template(self):
        result = tm.verify_template(
            "ubuntu", self.checksum
        )

        self.assertFalse(result["approved_for_deployment"])

    def test_invalid_vm_id(self):
        with self.assertRaises(ValueError):
            tm.validate_vm_id("../../unsafe")

    def test_valid_vm_id(self):
        vm_id = str(uuid.uuid4())

        self.assertEqual(
            tm.validate_vm_id(vm_id),
            vm_id
        )

    def test_instance_creation(self):
        result = self.create_instance()

        self.assertTrue(
            Path(result["disk_path"]).exists()
        )

    def test_independent_instances(self):
        first = self.create_instance()
        second = self.create_instance()

        self.assertNotEqual(
            first["disk_path"],
            second["disk_path"]
        )

    def test_master_unchanged(self):
        self.create_instance()
        self.create_instance()

        self.assertEqual(
            calculate_sha256(self.base),
            self.checksum
        )

    def test_duplicate_instance(self):
        vm_id = str(uuid.uuid4())
        self.create_instance(vm_id)

        with self.assertRaises(FileExistsError):
            self.create_instance(vm_id)

    def test_insufficient_disk_size(self):
        with self.assertRaises(ValueError):
            self.create_instance(disk_gib=10)

    def test_custom_disk_size(self):
        result = self.create_instance(disk_gib=40)

        info = tm.get_disk_info(
            result["disk_path"]
        )

        self.assertEqual(
            info["virtual-size"],
            40 * 1024 ** 3
        )

    def test_instance_permissions(self):
        result = self.create_instance()

        permissions = (
            Path(result["disk_path"]).stat().st_mode
            & 0o777
        )

        self.assertEqual(permissions, 0o600)

    def test_unapproved_instance(self):
        result = self.create_instance()

        self.assertFalse(result["approved_for_deployment"])

    def test_template_with_backing_file(self):
        path = self.templates / "debian.qcow2"

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                "-F", "qcow2",
                "-b", str(self.base),
                str(path), "30G"
            ],
            capture_output=True,
            check=True
        )

        with self.assertRaises(ValueError):
            tm.validate_template_disk("debian")

    def test_template_symbolic_link(self):
        link = self.templates / "debian.qcow2"
        link.symlink_to(self.base)

        with self.assertRaises(ValueError):
            tm.get_template_path("debian")


if __name__ == "__main__":
    unittest.main()
