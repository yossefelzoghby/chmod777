"""Tests: workspace path safety, archive extraction, Dockerfile CRUD."""

import io
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from docker_management.dockerfile_manager import DockerfileManager  # noqa: E402
from docker_management.runtime_interface import (  # noqa: E402
    NotFound,
    PolicyViolation,
    QuotaExceeded,
    ValidationError,
)
from docker_management.workspace_manager import (  # noqa: E402
    WorkspaceLimits,
    WorkspaceManager,
)

GOOD = "FROM docker.io/library/python:3.12-slim\nRUN pip install --no-cache-dir flask\n"


class WorkspacePathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = WorkspaceManager(self.tmp.name)
        self.ws.ensure_owner_root("tenant-a")

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_and_read_inside_owner(self):
        self.ws.write_file("tenant-a", "default/Dockerfile", GOOD)
        self.assertEqual(self.ws.read_file("tenant-a", "default/Dockerfile"), GOOD)

    def test_traversal_is_refused(self):
        for path in ("../secret", "default/../../etc/passwd", "..%2fsecret"):
            with self.assertRaises((PolicyViolation, ValidationError), msg=path):
                self.ws.write_file("tenant-a", path, "x")

    def test_absolute_path_is_refused(self):
        with self.assertRaises(PolicyViolation):
            self.ws.write_file("tenant-a", "/etc/cron.d/evil", "x")

    def test_symlink_escape_is_refused(self):
        owner_root = self.ws.owner_root("tenant-a")
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (owner_root / "link").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(PolicyViolation):
            self.ws.write_file("tenant-a", "link/escaped.txt", "x")

    def test_other_owner_cannot_read(self):
        self.ws.write_file("tenant-a", "default/Dockerfile", GOOD)
        self.ws.ensure_owner_root("tenant-b")
        with self.assertRaises(NotFound):
            self.ws.read_file("tenant-b", "default/Dockerfile")

    def test_file_quota(self):
        ws = WorkspaceManager(self.tmp.name, WorkspaceLimits(max_file_bytes=10))
        ws.ensure_owner_root("tenant-a")
        with self.assertRaises(QuotaExceeded):
            ws.write_file("tenant-a", "default/big", "x" * 11)

    def test_invalid_owner_id_is_refused(self):
        with self.assertRaises(ValidationError):
            self.ws.owner_root("../escape")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = WorkspaceManager(self.tmp.name)
        self.ws.ensure_owner_root("tenant-a")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _tar(entries):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name, payload in entries:
                info = tarfile.TarInfo(name)
                data = payload.encode()
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    def test_safe_archive_extracts(self):
        data = self._tar([("Dockerfile", GOOD), ("app/main.py", "print(1)")])
        result = self.ws.extract_archive("tenant-a", "proj", data)
        self.assertEqual(result["entries"], 2)
        self.assertEqual(
            self.ws.read_file("tenant-a", "proj/app/main.py"), "print(1)"
        )

    def test_traversal_member_is_refused(self):
        data = self._tar([("../escape.txt", "x")])
        with self.assertRaises(PolicyViolation):
            self.ws.extract_archive("tenant-a", "proj", data)

    def test_absolute_member_is_refused(self):
        data = self._tar([("/etc/passwd", "x")])
        with self.assertRaises(PolicyViolation):
            self.ws.extract_archive("tenant-a", "proj", data)

    def test_symlink_member_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            archive.addfile(info)
        with self.assertRaises(PolicyViolation):
            self.ws.extract_archive("tenant-a", "proj", buffer.getvalue())

    def test_special_file_member_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            info = tarfile.TarInfo("fifo")
            info.type = tarfile.FIFOTYPE
            archive.addfile(info)
        with self.assertRaises(PolicyViolation):
            self.ws.extract_archive("tenant-a", "proj", buffer.getvalue())

    def test_zip_traversal_is_refused(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../escape.txt", "x")
        with self.assertRaises(PolicyViolation):
            self.ws.extract_archive("tenant-a", "proj", buffer.getvalue(), archive_format="zip")

    def test_entry_count_limit(self):
        ws = WorkspaceManager(self.tmp.name, WorkspaceLimits(max_archive_entries=1))
        ws.ensure_owner_root("tenant-a")
        data = self._tar([("a", "1"), ("b", "2")])
        with self.assertRaises(QuotaExceeded):
            ws.extract_archive("tenant-a", "proj", data)


class DockerfileManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = WorkspaceManager(self.tmp.name)
        self.ws.ensure_owner_root("tenant-a")
        self.manager = DockerfileManager(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_read_update_delete(self):
        record = self.manager.create_dockerfile("tenant-a", "web", GOOD, project="proj")
        self.assertEqual(record.version, 1)
        read = self.manager.read_dockerfile("tenant-a", record.internal_id)
        self.assertEqual(read["content"], GOOD)
        updated = self.manager.update_dockerfile(
            "tenant-a", record.internal_id, GOOD + "CMD [\"python\", \"-m\", \"flask\"]\n"
        )
        self.assertEqual(updated.version, 2)
        self.assertEqual(len(self.manager.list_dockerfiles("tenant-a", "proj")), 1)
        self.assertTrue(self.manager.delete_dockerfile("tenant-a", record.internal_id))
        self.assertEqual(self.manager.list_dockerfiles("tenant-a"), [])

    def test_duplicate_name_rejected(self):
        self.manager.create_dockerfile("tenant-a", "web", GOOD, project="proj")
        with self.assertRaises(ValidationError):
            self.manager.create_dockerfile("tenant-a", "web", GOOD, project="proj")

    def test_missing_from_rejected(self):
        with self.assertRaises(ValidationError):
            self.manager.create_dockerfile("tenant-a", "web", "RUN echo hi\n", project="proj")

    def test_from_must_be_first(self):
        with self.assertRaises(ValidationError):
            self.manager.create_dockerfile(
                "tenant-a", "web", "ARG BASE=python\nFROM docker.io/library/python:3.12\n", project="proj"
            )

    def test_empty_content_rejected(self):
        with self.assertRaises(ValidationError):
            self.manager.create_dockerfile("tenant-a", "web", "   \n", project="proj")

    def test_traversal_in_relative_path_rejected(self):
        with self.assertRaises((PolicyViolation, ValidationError)):
            self.manager.create_dockerfile(
                "tenant-a", "web", GOOD, project="proj", relative_path="../../escape"
            )

    def test_other_owner_cannot_read_record(self):
        record = self.manager.create_dockerfile("tenant-a", "web", GOOD, project="proj")
        self.ws.ensure_owner_root("tenant-b")
        with self.assertRaises(NotFound):
            self.manager.read_dockerfile("tenant-b", record.internal_id)

    def test_build_context_summary(self):
        record = self.manager.create_dockerfile("tenant-a", "web", GOOD, project="proj")
        context = self.manager.build_context("tenant-a", record.internal_id)
        self.assertEqual(context["files"], 1)
        self.assertIn("proj", context["context_dir"])


if __name__ == "__main__":
    unittest.main()
