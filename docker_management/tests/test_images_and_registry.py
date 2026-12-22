"""Tests: image references, registry guardrails, image and build operations."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from docker_management.image_manager import ImageManager  # noqa: E402
from docker_management.registry_manager import (  # noqa: E402
    RegistryManager,
    RegistryRateLimited,
    RegistryUnavailable,
    TagNotFound,
)
from docker_management.runtime_interface import (  # noqa: E402
    CommandResult,
    ImageReference,
    NotFound,
    PolicyViolation,
    ValidationError,
)
from docker_management.workspace_manager import WorkspaceManager  # noqa: E402


class ImageReferenceTests(unittest.TestCase):
    def test_short_name_is_fully_qualified(self):
        ref = ImageReference.parse("nginx")
        self.assertEqual(str(ref), "docker.io/library/nginx")

    def test_tag_and_registry_are_preserved(self):
        self.assertEqual(
            str(ImageReference.parse("nginx:1.27")), "docker.io/library/nginx:1.27"
        )
        self.assertEqual(
            str(ImageReference.parse("ghcr.io/team/app:1.0")), "ghcr.io/team/app:1.0"
        )

    def test_digest_reference(self):
        digest = "sha256:" + "a" * 64
        ref = ImageReference.parse(f"docker.io/library/nginx@{digest}")
        self.assertEqual(ref.digest, digest)

    def test_invalid_references_are_rejected(self):
        for text in ("", "-rm", "NGINX", "nginx:bad tag", "nginx@sha256:xyz", "a/b/c:tag!"):
            with self.assertRaises(ValidationError, msg=text):
                ImageReference.parse(text)


class RegistryGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def transport(url, headers, timeout):
            self.calls.append(url)
            if "search" in url:
                return 200, {
                    "results": [
                        {
                            "repo_name": "library/nginx",
                            "short_description": "web server",
                            "star_count": 10,
                            "pull_count": 100,
                            "is_official": True,
                            "is_automated": False,
                        }
                    ]
                }
            return 200, {
                "results": [
                    {
                        "name": "1.27",
                        "last_updated": "2026-01-01T00:00:00Z",
                        "digest": "sha256:" + "b" * 64,
                        "full_size": 123,
                        "images": [{"architecture": "amd64"}],
                    }
                ]
            }

        self.manager = RegistryManager(transport=transport)

    def test_search_returns_hits(self):
        hits = self.manager.search("nginx")
        self.assertEqual(hits[0].name, "library/nginx")
        self.assertTrue(hits[0].is_official)

    def test_tags_are_listed(self):
        tags = self.manager.get_available_tags(ImageReference.parse("nginx:1.27"))
        self.assertEqual(tags[0].name, "1.27")
        self.assertEqual(tags[0].architectures, ("amd64",))

    def test_unapproved_registry_is_refused(self):
        with self.assertRaises(ValidationError):
            self.manager.get_available_tags(ImageReference.parse("ghcr.io/team/app:1"))

    def test_empty_query_is_refused(self):
        with self.assertRaises(ValidationError):
            self.manager.search("  ")


class RegistryErrorTests(unittest.TestCase):
    def test_rate_limit_is_reported(self):
        def transport(url, headers, timeout):
            raise RegistryRateLimited("rate limited")

        with self.assertRaises(RegistryRateLimited):
            RegistryManager(transport=transport).search("nginx")

    def test_missing_repository_is_reported(self):
        def transport(url, headers, timeout):
            raise TagNotFound("missing")

        with self.assertRaises(TagNotFound):
            RegistryManager(transport=transport).get_available_tags(
                ImageReference.parse("nginx:9.9")
            )

    def test_network_error_is_reported(self):
        def transport(url, headers, timeout):
            raise RegistryUnavailable("offline")

        with self.assertRaises(RegistryUnavailable):
            RegistryManager(transport=transport).search("nginx")


class FakeImageRuntime:
    def __init__(self, pull_ok=True, in_use=False):
        self.calls = []
        self.pull_ok = pull_ok
        self.in_use = in_use

    def run(self, args, timeout=None):
        args = [str(a) for a in args]
        self.calls.append(tuple(args))
        if args[:2] == ["image", "ls"]:
            return CommandResult(
                tuple(args),
                0,
                json.dumps(
                    [
                        {
                            "Id": "sha256:111",
                            "Repository": "docker.io/library/nginx",
                            "Tag": "1.27",
                            "Digest": "sha256:" + "c" * 64,
                            "Size": 142000000,
                            "CreatedAt": "2026-01-01T00:00:00Z",
                            "Architecture": "amd64",
                        }
                    ]
                ),
                "",
                0.01,
            )
        if args[:2] == ["image", "inspect"]:
            return CommandResult(
                tuple(args),
                0,
                json.dumps(
                    [
                        {
                            "Id": "sha256:111",
                            "Digests": ["sha256:" + "c" * 64],
                            "Size": 142000000,
                            "Created": "2026-01-01T00:00:00Z",
                            "Architecture": "amd64",
                            "Os": "linux",
                            "Labels": {},
                        }
                    ]
                ),
                "",
                0.01,
            )
        if args[:2] == ["image", "exists"]:
            return CommandResult(tuple(args), 0, "", "", 0.01)
        if args[:2] == ["image", "rm"]:
            return CommandResult(tuple(args), 0, "removed", "", 0.01)
        if args[0] == "pull":
            if self.pull_ok:
                return CommandResult(tuple(args), 0, "pulled\n", "", 0.01)
            return CommandResult(tuple(args), 125, "", "manifest unknown", 0.01)
        if args[0] == "build":
            return CommandResult(tuple(args), 0, "built\n", "", 0.01)
        if args[0] == "ps":
            rows = [{"Id": "engine1"}] if self.in_use else []
            return CommandResult(tuple(args), 0, json.dumps(rows), "", 0.01)
        return CommandResult(tuple(args), 0, "", "", 0.01)


class ImageManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = WorkspaceManager(self.tmp.name)
        self.ws.ensure_owner_root("tenant-a")
        self.ws.write_file("tenant-a", "proj/Dockerfile", "FROM docker.io/library/alpine:3.20\n")
        self.registry = RegistryManager(transport=lambda url, headers, timeout: (200, {"results": []}))
        self.runtime = FakeImageRuntime()
        self.manager = ImageManager(
            runtime=self.runtime,
            owner_id="tenant-a",
            tenant_id="tenant-a",
            registry=self.registry,
            workspace=self.ws,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_images_shows_digest_and_owner(self):
        images = self.manager.list_images()
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].owner_id, "tenant-a")
        self.assertTrue(images[0].digest.startswith("sha256:"))

    def test_local_search(self):
        self.assertEqual(len(self.manager.search_local_images("nginx")), 1)
        self.assertEqual(len(self.manager.search_local_images("postgres")), 0)

    def test_inspect_image(self):
        details = self.manager.inspect_image("nginx:1.27")
        self.assertEqual(details["architecture"], "amd64")
        self.assertEqual(details["owner_id"], "tenant-a")

    def test_pull_requires_explicit_tag(self):
        with self.assertRaises(ValidationError):
            self.manager.pull_image("nginx")

    def test_pull_job_succeeds(self):
        job = self.manager.pull_image("nginx:1.27")
        self.assertEqual(job.state, "succeeded")
        self.assertEqual(self.manager.get_pull_status(job.job_id)["state"], "succeeded")

    def test_pull_failure_is_reported_not_hidden(self):
        manager = ImageManager(
            runtime=FakeImageRuntime(pull_ok=False),
            owner_id="tenant-a",
            tenant_id="tenant-a",
            registry=self.registry,
            workspace=self.ws,
        )
        job = manager.pull_image("nginx:1.27")
        self.assertEqual(job.state, "failed")
        self.assertIn("manifest unknown", job.error)

    def test_remove_refused_while_in_use(self):
        manager = ImageManager(
            runtime=FakeImageRuntime(in_use=True),
            owner_id="tenant-a",
            tenant_id="tenant-a",
            registry=self.registry,
            workspace=self.ws,
        )
        with self.assertRaises(PolicyViolation):
            manager.remove_image("nginx:1.27")

    def test_remove_when_unused(self):
        self.assertEqual(self.manager.remove_image("nginx:1.27")["removed"], "docker.io/library/nginx:1.27")

    def test_build_requires_tag(self):
        with self.assertRaises(ValidationError):
            self.manager.build_image("proj/Dockerfile", "nginx", "proj")

    def test_build_refuses_network(self):
        with self.assertRaises(PolicyViolation):
            self.manager.build_image("proj/Dockerfile", "docker.io/library/app:1", "proj", network="host")

    def test_build_refuses_secret_build_args(self):
        with self.assertRaises(PolicyViolation):
            self.manager.build_image(
                "proj/Dockerfile",
                "docker.io/library/app:1",
                "proj",
                build_args={"DB_PASSWORD": "hunter2"},
            )

    def test_build_succeeds_with_lab_policy(self):
        job = self.manager.build_image("proj/Dockerfile", "docker.io/library/app:1", "proj")
        self.assertEqual(job.state, "succeeded")
        build_call = [c for c in self.runtime.calls if c[0] == "build"][0]
        self.assertIn("--network", build_call)
        self.assertIn("none", build_call)

    def test_build_log_stream(self):
        job = self.manager.build_image("proj/Dockerfile", "docker.io/library/app:1", "proj")
        stream = self.manager.stream_build_logs(job.job_id)
        self.assertEqual(stream["state"], "succeeded")
        self.assertTrue(stream["lines"])

    def test_unknown_job_is_not_found(self):
        with self.assertRaises(NotFound):
            self.manager.get_build_status("nope")


if __name__ == "__main__":
    unittest.main()
