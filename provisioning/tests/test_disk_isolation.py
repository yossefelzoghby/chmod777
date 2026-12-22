
import uuid
import tempfile
import subprocess
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import template_manager as tm
from provisioning.image_manager import calculate_sha256


class TestDiskIsolation(unittest.TestCase):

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
                "qemu-img", "create", "-f", "qcow2",
                str(self.base), "30G"
            ],
            capture_output=True,
            check=True
        )

        self.base.chmod(0o400)
        self.checksum = calculate_sha256(self.base)

        self.disk_a = self.create_disk()
        self.disk_b = self.create_disk()

    def create_disk(self):
        result = tm.create_instance_disk(
            str(uuid.uuid4()),
            "ubuntu",
            self.checksum,
            30
        )

        return Path(result["disk_path"])

    def write_pattern(self, disk, pattern):
        subprocess.run(
            [
                "qemu-io", "-f", "qcow2",
                "-c", f"write -P {pattern} 0 4096",
                str(disk)
            ],
            capture_output=True,
            check=True
        )

    def verify_pattern(self, disk, pattern):
        result = subprocess.run(
            [
                "qemu-io", "-r", "-f", "qcow2",
                "-c", f"read -P {pattern} 0 4096",
                str(disk)
            ],
            capture_output=True,
            text=True,
            check=True
        )

        self.assertNotIn(
            "verification failed",
            result.stdout.lower() + result.stderr.lower()
        )

    def test_independent_disk_writes(self):
        self.write_pattern(self.disk_a, "0xAA")
        self.write_pattern(self.disk_b, "0xBB")

        self.verify_pattern(self.disk_a, "0xAA")
        self.verify_pattern(self.disk_b, "0xBB")

    def test_master_checksum_unchanged(self):
        self.write_pattern(self.disk_a, "0xAA")
        self.write_pattern(self.disk_b, "0xBB")

        self.assertEqual(
            calculate_sha256(self.base),
            self.checksum
        )

    def test_second_disk_unchanged(self):
        original = calculate_sha256(self.disk_b)

        self.write_pattern(self.disk_a, "0xAA")

        self.assertEqual(
            calculate_sha256(self.disk_b),
            original
        )

        self.verify_pattern(self.disk_b, "0x00")

    def test_master_data_unchanged(self):
        self.write_pattern(self.disk_a, "0xAA")

        self.verify_pattern(self.base, "0x00")

    def test_instance_backing_file(self):
        info = tm.get_disk_info(self.disk_a)

        self.assertEqual(
            info["full-backing-filename"],
            str(self.base.resolve())
        )


if __name__ == "__main__":
    unittest.main()
