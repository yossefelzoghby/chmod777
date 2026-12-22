
import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import image_manager as im


class TestImageManager(unittest.TestCase):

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

        im.initialize_storage()

        self.content = b"test operating system image"
        self.image = im.IMAGES_DIR / "test.img"
        self.image.write_bytes(self.content)

        self.checksum = hashlib.sha256(
            self.content
        ).hexdigest()

    def test_storage_creation(self):
        self.assertTrue(im.STORAGE_ROOT.is_dir())
        self.assertTrue(im.IMAGES_DIR.is_dir())
        self.assertTrue(im.TEMPLATES_DIR.is_dir())
        self.assertTrue(im.INSTANCES_DIR.is_dir())
        self.assertTrue(im.QUARANTINE_DIR.is_dir())

    def test_storage_permissions(self):
        permissions = im.STORAGE_ROOT.stat().st_mode & 0o777
        self.assertEqual(permissions, 0o700)

    def test_valid_filename(self):
        result = im.get_safe_image_path("ubuntu.iso")
        self.assertEqual(result, im.IMAGES_DIR / "ubuntu.iso")

    def test_path_traversal(self):
        with self.assertRaises(ValueError):
            im.get_safe_image_path("../../secret.txt")

    def test_absolute_path(self):
        with self.assertRaises(ValueError):
            im.get_safe_image_path("/etc/passwd")

    def test_symbolic_link(self):
        link = im.IMAGES_DIR / "unsafe.img"
        link.symlink_to(self.image)

        with self.assertRaises(ValueError):
            im.get_safe_image_path("unsafe.img")

    def test_sha256_calculation(self):
        self.assertEqual(
            im.calculate_sha256(self.image),
            self.checksum
        )

    def test_valid_checksum(self):
        result = im.verify_image(
            self.image.name,
            self.checksum
        )

        self.assertTrue(result["verified"])

    def test_corrupted_image(self):
        self.image.write_bytes(b"corrupted data")

        result = im.verify_image(
            self.image.name,
            self.checksum
        )

        self.assertFalse(result["verified"])

    def test_invalid_checksum(self):
        with self.assertRaises(ValueError):
            im.verify_image(self.image.name, "invalid")

    def test_missing_image(self):
        with self.assertRaises(FileNotFoundError):
            im.verify_image("missing.img", self.checksum)

    def test_trusted_sources_count(self):
        self.assertEqual(len(im.load_trusted_sources()), 13)

    def test_trusted_source(self):
        self.assertTrue(
            im.validate_source_url(
                "ubuntu",
                "https://releases.ubuntu.com/"
            )
        )

    def test_untrusted_source(self):
        with self.assertRaises(ValueError):
            im.validate_source_url(
                "ubuntu",
                "https://unknown.example/image.iso"
            )

    def test_http_rejection(self):
        with self.assertRaises(ValueError):
            im.validate_source_url(
                "ubuntu",
                "http://releases.ubuntu.com/"
            )

    def test_fake_domain(self):
        with self.assertRaises(ValueError):
            im.validate_source_url(
                "ubuntu",
                "https://releases.ubuntu.com.evil.com/"
            )

    def test_wrong_os_source(self):
        with self.assertRaises(ValueError):
            im.validate_source_url(
                "ubuntu",
                "https://download.microsoft.com/"
            )

    def test_quarantine(self):
        destination = im.quarantine_image(self.image)

        self.assertFalse(self.image.exists())
        self.assertTrue(destination.exists())
        self.assertEqual(destination.parent, im.QUARANTINE_DIR)

    def test_untrusted_download(self):
        with self.assertRaises(ValueError):
            im.download_image(
                "ubuntu",
                "https://evil.example/image.iso",
                "ubuntu.iso",
                self.checksum
            )

    def test_invalid_download_checksum(self):
        with self.assertRaises(ValueError):
            im.download_image(
                "ubuntu",
                "https://releases.ubuntu.com/image.iso",
                "ubuntu.iso",
                "invalid"
            )


if __name__ == "__main__":
    unittest.main()
