import tempfile, unittest
from pathlib import Path
from decimal import Decimal
from unittest.mock import Mock
from billing.storage_interface import SQLiteStorage
from docker_management.security_policy import HostSecurityContext
from docker_management.runtime_interface import Allocation, ContainerSpec, ImageReference
from integration.local_podman import LocalPodman,LaptopPolicy,canonical,check_build
from integration.local_cloud import CloudError
from integration.ssh_local import qemu_owns_listener
from docker_management.runtime_interface import PodmanError
class RuntimeIntegration(unittest.TestCase):
    def test_ssh_listener_ownership(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);base=root/"42";(base/"fd").mkdir(parents=True);(base/"net").mkdir()
            (base/"fd/9").symlink_to("socket:[9876]")
            (base/"net/tcp").write_text("header\n 0: 0100007F:9C40 00000000:0000 0A 00000000:00000000 00:00000000 00000000 1000 0 9876 1 0\n")
            self.assertTrue(qemu_owns_listener(42,40000,root))
            self.assertFalse(qemu_owns_listener(43,40000,root))
            self.assertFalse(qemu_owns_listener(42,40001,root))
            (base/"fd/9").unlink();(base/"fd/9").symlink_to("socket:[111]")
            self.assertFalse(qemu_owns_listener(42,40000,root))
    def test_registry_scope(self):
        self.assertEqual(canonical("alpine:3.20"),"docker.io/library/alpine:3.20")
        for ref in ("alpine","evil.example/a:1","--privileged","alpine:3.20\n"):
            with self.assertRaises((CloudError,PodmanError)):canonical(ref)
    def test_build_rejects_external_context(self):
        check_build('FROM alpine:3.20\nRUN echo test\n')
        for data in ("FROM alpine:3.20\nRUN --mount=type=bind,target=/host ls", "FROM alpine:3.20\nADD https://example.invalid/file /","FROM evil.example/a:1"," # syntax=example.invalid/foo"):
            with self.assertRaises((CloudError,PodmanError)):check_build(data)
    def test_policy_keeps_isolation(self):
        policy=LaptopPolicy(HostSecurityContext(True,"v2",True),"/usr/share/containers/seccomp.json")
        spec=ContainerSpec("operator","operator",ImageReference.parse("alpine:3.20"),"unit",Allocation(Decimal("1"),256,1),network="none")
        result=policy.evaluate(spec)
        self.assertTrue(result.allowed)
        self.assertIn("--read-only",result.flags)
        self.assertIn("no-new-privileges",result.flags)
        self.assertIn("seccomp=/usr/share/containers/seccomp.json",result.flags)
        self.assertIn("never",result.flags)
        self.assertFalse(policy.evaluate(spec,privileged=True).allowed)
    def test_scan_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            storage=SQLiteStorage()
            try:
                p=LocalPodman("operator",Path(d),storage)
                p.ready=True
                p.image_id=Mock(return_value="actual")
                p.scans={"docker.io/library/alpine:3.20":{"status":"passed","time":__import__("time").time(),"id":"different"}}
                with self.assertRaises(CloudError):p.create({"image":"alpine:3.20"})
            finally: storage.close()
if __name__=="__main__":unittest.main()
