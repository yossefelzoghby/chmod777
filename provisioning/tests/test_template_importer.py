import stat
import subprocess
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning import template_importer as importer
from provisioning import template_registry as registry
from provisioning import template_manager as tm

from provisioning.catalog_manager import get_template
from provisioning.image_manager import calculate_sha256


class TestTemplateImporter(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.templates = self.root / "templates"
        self.registry_dir = self.root / "registry"
        self.quarantine = self.root / "quarantine"

        self.templates.mkdir(mode=0o700)
        self.quarantine.mkdir(mode=0o700)

        self.source = self.root / "source.qcow2"

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                str(self.source),
                "30G"
            ],
            check=True,
            capture_output=True
        )

        self.checksum = calculate_sha256(self.source)

        self.metadata = get_template("ubuntu")
        self.metadata["template_sha256"] = self.checksum

        self.destination = self.templates / "ubuntu.qcow2"

        def isolated_catalog(os_id):

            if os_id == "ubuntu":
                return self.metadata.copy()

            return get_template(os_id)

        patches = [
            patch.object(
                tm,
                "TEMPLATES_DIR",
                self.templates
            ),
            patch.object(
                registry,
                "REGISTRY_DIR",
                self.registry_dir
            ),
            patch.object(
                importer,
                "QUARANTINE_DIR",
                self.quarantine
            ),
            patch.object(
                importer,
                "initialize_storage"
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
                registry,
                "get_template",
                side_effect=isolated_catalog
            )
        ]

        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def import_valid(self):

        return importer.import_template(
            "ubuntu",
            self.source
        )

    def test_valid_import(self):

        result = self.import_valid()

        self.assertTrue(result["imported"])
        self.assertTrue(result["integrity_verified"])
        self.assertTrue(self.destination.is_file())

        self.assertEqual(
            calculate_sha256(self.destination),
            self.checksum
        )

        self.assertFalse(
            result["approved_for_deployment"]
        )

    def test_original_source_preserved(self):

        original_mode = stat.S_IMODE(
            self.source.stat().st_mode
        )

        self.import_valid()

        self.assertTrue(self.source.is_file())

        self.assertEqual(
            calculate_sha256(self.source),
            self.checksum
        )

        self.assertEqual(
            stat.S_IMODE(self.source.stat().st_mode),
            original_mode
        )

    def test_imported_master_protected(self):

        self.import_valid()

        self.assertEqual(
            stat.S_IMODE(self.destination.stat().st_mode),
            0o400
        )

    def test_automatic_registry_entry(self):

        self.import_valid()

        record = registry.load_registered_template("ubuntu")

        self.assertEqual(
            record["sha256"],
            self.checksum
        )

    def test_duplicate_import_rejected(self):

        self.import_valid()

        with self.assertRaises(FileExistsError):

            self.import_valid()

    def test_checksum_mismatch_quarantined(self):

        self.metadata["template_sha256"] = "0" * 64

        with self.assertRaises(ValueError):

            self.import_valid()

        self.assertFalse(self.destination.exists())
        self.assertTrue(self.source.exists())

        files = list(self.quarantine.iterdir())

        self.assertEqual(len(files), 1)

        self.assertEqual(
            calculate_sha256(files[0]),
            self.checksum
        )

    def test_invalid_format_rejected(self):

        self.source.write_bytes(b"not a qcow2 image")

        self.metadata["template_sha256"] = (
            calculate_sha256(self.source)
        )

        with self.assertRaises(
            (ValueError, subprocess.SubprocessError)
        ):

            self.import_valid()

        self.assertFalse(self.destination.exists())
        self.assertTrue(self.source.exists())
        self.assertEqual(len(list(self.quarantine.iterdir())), 1)

    def test_backing_file_rejected(self):

        original = self.root / "backing-master.qcow2"

        self.source.rename(original)

        subprocess.run(
            [
                "qemu-img", "create",
                "-f", "qcow2",
                "-F", "qcow2",
                "-b", str(original),
                str(self.source)
            ],
            check=True,
            capture_output=True
        )

        self.metadata["template_sha256"] = (
            calculate_sha256(self.source)
        )

        with self.assertRaises(ValueError):

            self.import_valid()

        self.assertFalse(self.destination.exists())
        self.assertEqual(len(list(self.quarantine.iterdir())), 1)

    def test_symbolic_source_rejected(self):

        link = self.root / "link.qcow2"

        link.symlink_to(self.source)

        with self.assertRaises(ValueError):

            importer.import_template("ubuntu", link)

    def test_missing_source_rejected(self):

        self.source.unlink()

        with self.assertRaises(FileNotFoundError):

            self.import_valid()

    def test_deferred_os_rejected(self):

        with self.assertRaises(ValueError):

            importer.import_template(
                "windows-server-2022-core",
                self.source
            )

    def test_failed_registration_cleanup(self):

        with patch.object(
            registry,
            "register_template",
            side_effect=ValueError("Simulated registry failure")
        ):

            with self.assertRaises(ValueError):

                self.import_valid()

        self.assertFalse(self.destination.exists())

        self.assertTrue(self.source.exists())

        self.assertEqual(
            list(self.templates.glob("*.part")),
            []
        )

    def test_temporary_file_cleanup(self):

        self.import_valid()

        self.assertEqual(
            list(self.templates.glob("*.part")),
            []
        )


if __name__ == "__main__":
    unittest.main()
