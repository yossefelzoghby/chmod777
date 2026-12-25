import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock

from virtualization.domain_builder import generate_mac
from virtualization.real_domain_builder import build_real_domain_xml

from virtualization.real_domain_security import (
    parse_domain,
    check_attachment,
    check_firmware,
)

from virtualization.real_libvirt_connection import (
    RealLibvirtConnection,
)

from virtualization.validators import VMError


class TestRealDomainSecurityUnit(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

        self.addCleanup(
            self.tmp.cleanup
        )

        self.vm_id = str(uuid4())

        directory = (
            Path(self.tmp.name) / self.vm_id
        )

        directory.mkdir()

        self.disk = directory / "disk.qcow2"

        self.disk.touch()

        self.network = "lab-tenant-a"

        self.vm = {
            "vm_id": self.vm_id,
            "os_id": "windows-11",
            "vcpu": 2,
            "ram_mib": 4096,
            "vnc": True,
            "mac": generate_mac(self.vm_id),
        }

        self.profile = {
            "firmware": "uefi",
            "secure_boot": True,
            "tpm": True,
        }

        self.xml = build_real_domain_xml(
            self.vm,
            self.disk,
            self.network,
            self.profile,
        )

    def validate(self, root):
        root = parse_domain(
            ET.tostring(
                root,
                encoding="unicode",
            ),
            self.vm_id,
        )

        check_attachment(
            root,
            self.vm_id,
            self.disk,
            self.network,
            self.vm["mac"],
            self.vm["vnc"],
        )

        check_firmware(
            root,
            self.profile,
        )

    def test_safe_profile(self):
        self.validate(
            ET.fromstring(self.xml)
        )

    def test_untrusted_host_device(self):
        root = ET.fromstring(self.xml)

        ET.SubElement(
            root.find("devices"),
            "hostdev",
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def test_wrong_disk(self):
        root = ET.fromstring(self.xml)

        root.find(
            "./devices/disk/source"
        ).set(
            "file",
            "/unapproved/disk.qcow2",
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def test_wrong_network(self):
        root = ET.fromstring(self.xml)

        root.find(
            "./devices/interface/source"
        ).set(
            "network",
            "tenant-b",
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def test_public_vnc(self):
        root = ET.fromstring(self.xml)

        root.find(
            "./devices/graphics"
        ).set(
            "listen",
            "0.0.0.0",
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def test_security_disabled(self):
        root = ET.fromstring(self.xml)

        root.find("seclabel").set(
            "type",
            "none",
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def test_wrong_secure_boot(self):
        root = ET.fromstring(self.xml)

        root.find(
            "./os/firmware/feature"
        ).set(
            "enabled",
            "no",
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def test_shared_tpm_state_rejected(self):
        root = ET.fromstring(self.xml)

        ET.SubElement(
            root.find("./devices/tpm/backend"),
            "source",
            {
                "type": "dir",
                "path": "/shared",
            },
        )

        with self.assertRaises(VMError):
            self.validate(root)

    def adapter_and_domain(self):
        # Unit-test double, not real KVM execution.

        class LibvirtError(Exception):
            pass

        adapter = RealLibvirtConnection.__new__(
            RealLibvirtConnection
        )

        adapter.lock = threading.RLock()

        adapter.libvirt = SimpleNamespace(
            libvirtError=LibvirtError,
            VIR_DOMAIN_XML_INACTIVE=2,

            VIR_DOMAIN_UNDEFINE_NVRAM=4,
            VIR_DOMAIN_UNDEFINE_KEEP_NVRAM=8,

            VIR_DOMAIN_UNDEFINE_TPM=32,
            VIR_DOMAIN_UNDEFINE_KEEP_TPM=64,
        )

        domain = Mock()

        domain.isActive.return_value = False
        domain.XMLDesc.return_value = self.xml

        adapter._state = lambda domain: "stopped"

        adapter.get_domain = Mock(
            side_effect=[
                domain,
                VMError("NOT_FOUND", "Absent"),
            ]
        )

        return adapter, domain

    def test_delete_removes_firmware_flags(self):
        adapter, domain = self.adapter_and_domain()

        self.assertEqual(
            adapter.transition(
                self.vm_id,
                "delete",
                retain_firmware=False,
            ),
            "deleted",
        )

        domain.undefineFlags.assert_called_once_with(
            4 | 32
        )

    def test_delete_retains_firmware_flags(self):
        adapter, domain = self.adapter_and_domain()

        self.assertEqual(
            adapter.transition(
                self.vm_id,
                "delete",
                retain_firmware=True,
            ),
            "deleted",
        )

        domain.undefineFlags.assert_called_once_with(
            8 | 64
        )

    def test_unknown_firmware_policy_fails_closed(self):
        adapter, domain = self.adapter_and_domain()

        del adapter.libvirt.VIR_DOMAIN_UNDEFINE_KEEP_TPM

        with self.assertRaises(VMError):
            adapter.transition(
                self.vm_id,
                "delete",
                retain_firmware=True,
            )

        domain.undefineFlags.assert_not_called()