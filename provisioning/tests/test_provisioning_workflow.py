import subprocess
import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from provisioning import template_importer as importer
from provisioning import template_registry as registry
from provisioning import template_manager as tm
from provisioning import provisioning_manager as pm

from provisioning.cloud_init import generator

from provisioning.catalog_manager import get_template
from provisioning.image_manager import calculate_sha256


class TestProvisioningWorkflow(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.templates = self.root / "templates"
        self.instances = self.root / "instances"
        self.registry_dir = self.root / "registry"
        self.seeds = self.root / "cloud_init"

        self.templates.mkdir()
        self.instances.mkdir()

        self.source = self.root / "source.qcow2"

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                str(self.source), "30G"
            ],
            check=True,
            capture_output=True
        )

        self.checksum = calculate_sha256(self.source)

        self.metadata = get_template("ubuntu")

        self.metadata["template_sha256"] = self.checksum

        self.context = {
            "owner_id": str(uuid.uuid4()),
            "resources": {
                "vcpu": 2,
                "ram_mib": 4096,
                "disk_gib": 30
            }
        }

        patches = [
            patch.object(tm, "TEMPLATES_DIR", self.templates),
            patch.object(tm, "INSTANCES_DIR", self.instances),
            patch.object(registry, "REGISTRY_DIR", self.registry_dir),
            patch.object(generator, "CLOUD_INIT_DIR", self.seeds),
            patch.object(tm, "initialize_storage"),
            patch.object(registry, "initialize_storage"),
            patch.object(importer, "initialize_storage"),
            patch.object(generator, "initialize_storage"),
            patch.object(
                registry,
                "get_template",
                return_value=self.metadata
            )
        ]

        for patcher in patches:

            patcher.start()
            self.addCleanup(patcher.stop)

    def identity(self, number):

        key = self.root / f"key-{number}"

        subprocess.run(
            [
                "ssh-keygen",
                "-t", "ed25519",
                "-N", "",
                "-f", str(key),
                "-q"
            ],
            check=True,
            capture_output=True
        )

        return {
            "hostname": f"workflow-test-{number}",
            "username": f"tenant{number}",
            "ssh_public_key": key.with_suffix(".pub")
            .read_text().strip()
        }

    def prepare(self, number):

        return pm.prepare_instance(
            str(uuid.uuid4()),
            "ubuntu",
            self.identity(number),
            self.context,
            development=True
        )

    def test_complete_provisioning_workflow(self):

        registration = importer.import_template(
            "ubuntu",
            self.source
        )

        self.assertTrue(registration["imported"])

        result = self.prepare(1)

        disk = Path(result["disk_path"])
        seed = Path(result["seed_path"])

        self.assertTrue(disk.is_file())
        self.assertTrue(seed.is_file())

        self.assertEqual(disk.stat().st_mode & 0o777, 0o600)
        self.assertEqual(seed.stat().st_mode & 0o777, 0o600)

        self.assertEqual(result["owner_id"], self.context["owner_id"])

        self.assertEqual(
            result["template_sha256"],
            self.checksum
        )

        info = tm.get_disk_info(disk)

        self.assertEqual(
            info["full-backing-filename"],
            str((self.templates / "ubuntu.qcow2").resolve())
        )

        self.assertTrue(result["test_only"])
        self.assertFalse(result["approved_for_deployment"])

    def test_two_independent_instances(self):

        importer.import_template(
            "ubuntu",
            self.source
        )

        first = self.prepare(1)
        second = self.prepare(2)

        self.assertNotEqual(first["vm_id"], second["vm_id"])
        self.assertNotEqual(first["hostname"], second["hostname"])
        self.assertNotEqual(first["disk_path"], second["disk_path"])
        self.assertNotEqual(first["seed_path"], second["seed_path"])

        for result in (first, second):

            self.assertTrue(Path(result["disk_path"]).is_file())
            self.assertTrue(Path(result["seed_path"]).is_file())

        master = self.templates / "ubuntu.qcow2"

        self.assertEqual(
            calculate_sha256(master),
            self.checksum
        )

    def test_missing_registration_rejected(self):

        with self.assertRaises(FileNotFoundError):

            self.prepare(1)

        self.assertEqual(list(self.instances.iterdir()), [])

    def test_default_mode_remains_disabled(self):

        result = pm.prepare_instance(
            str(uuid.uuid4()),
            "ubuntu",
            self.identity(1),
            self.context
        )

        self.assertEqual(result["status"], "rejected")

        self.assertEqual(
            result["error_code"],
            "TEMPLATE_UNAVAILABLE"
        )

    def test_invalid_development_mode(self):

        with self.assertRaises(ValueError):

            pm.prepare_instance(
                str(uuid.uuid4()),
                "ubuntu",
                self.identity(1),
                self.context,
                development="true"
            )


if __name__ == "__main__":
    unittest.main()