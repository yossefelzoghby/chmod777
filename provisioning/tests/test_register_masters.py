import contextlib
import io
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from provisioning.scripts import register_masters as script


class TestRegisterMasters(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.source = self.root / "source"
        self.destination = self.root / "templates"

        self.source.mkdir()
        self.destination.mkdir()

    def run_script(self, *arguments):

        with (
            patch.object(
                script, "TEMPLATES_DIR", self.destination
            ),
            patch.object(
                script, "import_template"
            ) as importer,
            patch.object(
                script, "load_registered_template"
            ) as registry,
            patch.object(
                sys, "argv", ["register_masters", *arguments]
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO())
        ):

            self.importer = importer
            self.registry = registry

            return script.main()

    def test_included_systems(self):

        systems = script.included_systems()

        self.assertEqual(len(systems), 11)
        self.assertIn("windows-11", systems)

        self.assertNotIn(
            "windows-server-2022-core", systems
        )

        self.assertNotIn(
            "windows-server-2022-desktop", systems
        )

    def test_existing_registration(self):

        (self.destination / "debian.qcow2").touch()

        result = self.run_script(
            "--verify-only", "--os-id", "debian"
        )

        self.assertEqual(result, 0)
        self.importer.assert_not_called()

        self.registry.assert_called_with("debian")

    def test_new_master_import(self):

        image = self.source / "debian.qcow2"
        image.touch()

        result = self.run_script(
            "--source-dir", str(self.source),
            "--os-id", "debian"
        )

        self.assertEqual(result, 0)

        self.importer.assert_called_once_with(
            "debian", image
        )

        self.registry.assert_called_once_with("debian")

    def test_multiple_master_imports(self):

        for os_id in ("debian", "fedora"):

            (self.source / f"{os_id}.qcow2").touch()

        result = self.run_script(
            "--source-dir", str(self.source),
            "--os-id", "debian", "fedora"
        )

        self.assertEqual(result, 0)
        self.assertEqual(self.importer.call_count, 2)
        self.assertEqual(self.registry.call_count, 2)

    def test_missing_source_rejected(self):

        with self.assertRaises(RuntimeError):

            self.run_script(
                "--source-dir", str(self.source),
                "--os-id", "debian"
            )

        self.importer.assert_not_called()

    def test_missing_registration_rejected(self):

        with self.assertRaises(RuntimeError):

            self.run_script(
                "--verify-only",
                "--os-id", "debian"
            )

        self.importer.assert_not_called()

    def test_excluded_os_rejected(self):

        with self.assertRaises(SystemExit) as error:

            self.run_script(
                "--verify-only",
                "--os-id", "windows-server-2022-core"
            )

        self.assertEqual(error.exception.code, 2)
        self.importer.assert_not_called()

    def test_unknown_os_rejected(self):

        with self.assertRaises(SystemExit) as error:

            self.run_script(
                "--verify-only",
                "--os-id", "unknown-os"
            )

        self.assertEqual(error.exception.code, 2)
        self.importer.assert_not_called()

    def test_duplicate_os_rejected(self):

        with self.assertRaises(SystemExit) as error:

            self.run_script(
                "--verify-only",
                "--os-id", "debian", "debian"
            )

        self.assertEqual(error.exception.code, 2)
        self.importer.assert_not_called()

    def test_symbolic_source_rejected(self):

        target = self.root / "external.qcow2"
        target.touch()

        (self.source / "debian.qcow2").symlink_to(target)

        with self.assertRaises(RuntimeError):

            self.run_script(
                "--source-dir", str(self.source),
                "--os-id", "debian"
            )

        self.importer.assert_not_called()

    def test_symbolic_destination_rejected(self):

        target = self.root / "external.qcow2"
        target.touch()

        (
            self.destination / "debian.qcow2"
        ).symlink_to(target)

        with self.assertRaises(RuntimeError):

            self.run_script(
                "--verify-only",
                "--os-id", "debian"
            )

        self.importer.assert_not_called()

    def test_preflight_prevents_partial_import(self):

        (self.source / "debian.qcow2").touch()

        with self.assertRaises(RuntimeError):

            self.run_script(
                "--source-dir", str(self.source),
                "--os-id", "debian", "fedora"
            )

        self.importer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
