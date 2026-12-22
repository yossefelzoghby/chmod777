
import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import image_manager as im
from provisioning import manifest_manager as mm


class TestManifestManager(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        root = Path(self.temp.name) / "storage"

        directories = {
            "STORAGE_ROOT": root,
            "IMAGES_DIR": root / "images",
            "TEMPLATES_DIR": root / "templates",
            "INSTANCES_DIR": root / "instances",
            "QUARANTINE_DIR": root / "quarantine"
        }

        for name, path in directories.items():
            patcher = patch.object(im, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)

        patcher = patch.object(
            mm, "MANIFESTS_DIR", root / "manifests"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        im.initialize_storage()

        self.content = b"test operating system image"
        self.image = im.IMAGES_DIR / "test.img"
        self.image.write_bytes(self.content)

        self.checksum = hashlib.sha256(
            self.content
        ).hexdigest()

    def create_manifest(self, **overrides):
        arguments = {
            "os_id": "ubuntu",
            "filename": self.image.name,
            "source_url": (
                "https://releases.ubuntu.com/test.img"
            ),
            "expected_checksum": self.checksum,
            "version": "test",
            "license_info": "Test only",
            "verification_method": "SHA-256"
        }

        arguments.update(overrides)

        return mm.save_manifest(**arguments)

    def test_manifest_creation(self):
        manifest = self.create_manifest()

        self.assertEqual(manifest["os_id"], "ubuntu")
        self.assertEqual(manifest["sha256"], self.checksum)
        self.assertTrue(manifest["integrity_verified"])

    def test_manifest_loading(self):
        self.create_manifest()

        manifest = mm.load_manifest("ubuntu")

        self.assertEqual(manifest["sha256"], self.checksum)

    def test_manifest_permissions(self):
        self.create_manifest()

        path = mm.get_manifest_path("ubuntu")

        self.assertEqual(
            path.stat().st_mode & 0o777,
            0o600
        )

    def test_missing_manifest(self):
        with self.assertRaises(FileNotFoundError):
            mm.load_manifest("ubuntu")

    def test_unknown_os(self):
        with self.assertRaises(ValueError):
            mm.get_manifest_path("invalid-os")

    def test_invalid_checksum(self):
        with self.assertRaises(ValueError):
            self.create_manifest(
                expected_checksum="0" * 64
            )

    def test_untrusted_source(self):
        with self.assertRaises(ValueError):
            self.create_manifest(
                source_url="https://evil.example/test.img"
            )

    def test_missing_metadata(self):
        with self.assertRaises(ValueError):
            self.create_manifest(version="")

    def test_valid_image_integrity(self):
        self.create_manifest()

        result = mm.verify_manifest("ubuntu")

        self.assertTrue(result["integrity_verified"])

    def test_corrupted_image(self):
        self.create_manifest()

        self.image.write_bytes(b"corrupted image")

        result = mm.verify_manifest("ubuntu")

        self.assertFalse(result["integrity_verified"])
        self.assertFalse(result["approved_for_deployment"])

    def test_unapproved_deployment(self):
        self.create_manifest()

        result = mm.verify_manifest("ubuntu")

        self.assertFalse(result["approved_for_deployment"])

    def test_unverified_authenticity(self):
        manifest = self.create_manifest()

        self.assertFalse(manifest["authenticity_verified"])

    def test_source_query_rejection(self):
        with self.assertRaises(ValueError):
            self.create_manifest(
                source_url=(
                    "https://releases.ubuntu.com/"
                    "test.img?token=secret"
                )
            )

    def test_symbolic_link_rejection(self):
        mm.initialize_manifests()

        path = mm.MANIFESTS_DIR / "ubuntu.json"
        path.symlink_to(self.image)

        with self.assertRaises(ValueError):
            mm.get_manifest_path("ubuntu")


if __name__ == "__main__":
    unittest.main()
