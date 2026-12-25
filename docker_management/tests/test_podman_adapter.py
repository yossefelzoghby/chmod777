"""Tests: adapter allowlist, environment constraints, rootless fail-closed."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from docker_management.podman_runtime import (  # noqa: E402
    INFO_ROOTFUL_JSON,
    INFO_ROOTLESS_JSON,
    AdapterConfig,
    PodmanAdapter,
    RuntimeIdentity,
    SimulatedPodman,
)
from docker_management.runtime_interface import (  # noqa: E402
    PolicyViolation,
    RootlessRequired,
    ValidationError,
)

IDENTITY = RuntimeIdentity(
    tenant_id="tenant-a",
    username="tenant000",
    uid=30000,
    gid=30000,
    home="/srv/chmod777/tenants/tenant000",
    storage_root="/srv/chmod777/tenants/tenant000/.local/share/containers/storage",
    runtime_dir="/run/user/30000",
    workspace_root="/srv/chmod777/tenants/tenant000/workspace",
    subuid_start=200000,
    subuid_count=65536,
    subgid_start=200000,
    subgid_count=65536,
)


class FakeAdapter(PodmanAdapter):
    """Adapter whose process execution is stubbed, so we can test validation."""

    def __init__(self, info_json=INFO_ROOTLESS_JSON, **kwargs):
        super().__init__(IDENTITY, **kwargs)
        self.info_json = info_json
        self.executed = []

    def run(self, args, timeout=None):  # type: ignore[override]
        argv = self.validate_argv([self.config.binary, *args])
        self.executed.append(argv)
        from docker_management.runtime_interface import CommandResult

        stdout = self.info_json if args[:1] == ["info"] else ""
        return CommandResult(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr="", duration_seconds=0.01
        )


class ArgvValidationTests(unittest.TestCase):
    def setUp(self):
        self.adapter = FakeAdapter()

    def test_forbidden_flags_are_refused(self):
        for args in (
            ["create", "--privileged", "docker.io/library/nginx:1.27"],
            ["create", "--net=host", "docker.io/library/nginx:1.27"],
            ["create", "--pid=host", "docker.io/library/nginx:1.27"],
            ["create", "--cap-add", "SYS_ADMIN", "docker.io/library/nginx:1.27"],
            ["create", "--security-opt", "seccomp=unconfined", "docker.io/library/nginx:1.27"],
        ):
            with self.assertRaises(PolicyViolation, msg=str(args)):
                self.adapter.run(args)

    def test_non_allowlisted_subcommand_is_refused(self):
        for args in (
            ["system", "service", "tcp:localhost:8080"],
            ["run", "docker.io/library/nginx:1.27"],
            ["compose", "up"],
            ["secret", "ls"],
        ):
            with self.assertRaises(PolicyViolation, msg=str(args)):
                self.adapter.run(args)

    def test_host_bind_mount_is_refused(self):
        with self.assertRaises(PolicyViolation):
            self.adapter.run(["create", "--volume", "/etc:/host-etc", "img:1"])

    def test_policy_generated_tmpfs_is_allowed(self):
        spec = "/tmp:rw,noexec,nosuid,size=64m"
        result = self.adapter.run(["create", "--tmpfs", spec, "img:1", "sleep", "3600"])
        self.assertEqual(result.returncode, 0)

    def test_tmpfs_exception_does_not_allow_host_binds(self):
        for flag, spec in (
            ("--volume", "/tmp:rw,noexec,nosuid,size=64m"),
            ("-v", "/tmp:rw,noexec,nosuid,size=64m"),
            ("--tmpfs", "/etc:/host-etc"),
            ("--tmpfs", "/tmp:rw,size=64m"),
        ):
            with self.assertRaises(PolicyViolation, msg=spec):
                self.adapter.run(["create", flag, spec, "img:1"])

    def test_socket_reference_is_refused(self):
        with self.assertRaises(PolicyViolation):
            self.adapter.run(["create", "--volume", "vol:/run/podman/podman.sock", "img:1"])

    def test_control_characters_are_refused(self):
        with self.assertRaises(ValidationError):
            self.adapter.run(["create", "bad\nname"])

    def test_allowed_command_passes(self):
        result = self.adapter.run(["ps", "--all", "--format", "json"])
        self.assertEqual(result.returncode, 0)
        self.assertTrue(self.adapter.executed)

    def test_no_shell_is_used(self):
        """A shell metacharacter must reach Podman as a literal argument."""
        self.adapter.run(["create", "--name", "a;b", "img:1"])
        argv = self.adapter.executed[-1]
        self.assertIn("a;b", argv)
        self.assertEqual(argv[0], "/usr/bin/podman")


class EnvironmentTests(unittest.TestCase):
    def test_docker_host_is_rejected(self):
        with self.assertRaises(PolicyViolation):
            PodmanAdapter(IDENTITY, env_extra={"DOCKER_HOST": "tcp://127.0.0.1:2375"})

    def test_environment_is_minimal(self):
        env = PodmanAdapter(IDENTITY).environment()
        self.assertEqual(env["HOME"], IDENTITY.home)
        self.assertEqual(env["XDG_RUNTIME_DIR"], IDENTITY.runtime_dir)
        self.assertNotIn("DOCKER_HOST", env)
        self.assertEqual(env["PATH"], AdapterConfig().path)
        for key in ("SSH_AUTH_SOCK", "AWS_SECRET_ACCESS_KEY"):
            self.assertNotIn(key, env)


class RootlessFailClosedTests(unittest.TestCase):
    def test_rootful_runtime_is_refused(self):
        adapter = FakeAdapter(info_json=INFO_ROOTFUL_JSON)
        with self.assertRaises(RootlessRequired):
            adapter.facts()

    def test_cgroup_v1_is_refused(self):
        payload = INFO_ROOTLESS_JSON.replace('"cgroupVersion": "v2"', '"cgroupVersion": "v1"')
        adapter = FakeAdapter(info_json=payload)
        with self.assertRaises(RootlessRequired):
            adapter.facts()

    def test_unapproved_oci_runtime_is_refused(self):
        payload = INFO_ROOTLESS_JSON.replace('"name": "crun"', '"name": "kata"')
        adapter = FakeAdapter(info_json=payload)
        with self.assertRaises(RootlessRequired):
            adapter.facts()

    def test_shared_storage_root_is_refused(self):
        payload = INFO_ROOTLESS_JSON.replace(
            "/srv/chmod777/tenants/tenant000/.local/share/containers/storage", "/var/lib/containers/storage"
        )
        adapter = FakeAdapter(info_json=payload)
        with self.assertRaises(PolicyViolation):
            adapter.facts()

    def test_rootless_facts_are_accepted(self):
        facts = FakeAdapter().facts()
        self.assertTrue(facts.rootless)
        self.assertEqual(facts.cgroup_version, "v2")
        self.assertEqual(facts.oci_runtime, "crun")

    def test_simulated_runtime_is_marked_simulated(self):
        sim = SimulatedPodman()
        result = sim.run(["ps", "--all"])
        self.assertTrue(result.simulated)
        self.assertTrue(sim.facts().rootless)

    def test_simulated_rootful_raises(self):
        with self.assertRaises(RootlessRequired):
            SimulatedPodman(rootless=False).ensure_rootless()


if __name__ == "__main__":
    unittest.main()
