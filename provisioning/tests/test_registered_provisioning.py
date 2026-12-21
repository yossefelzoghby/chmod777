import tempfile
import unittest
import uuid

from pathlib import Path

from unittest.mock import Mock, patch

from provisioning import registered_provisioning as rp
from provisioning.catalog_manager import get_template


class TestRegisteredProvisioning(unittest.TestCase):

    def setUp(self):

        self.vm_id = str(uuid.uuid4())
        self.owner_id = str(uuid.uuid4())

        self.identity = {
            "hostname": "tenant-vm",
            "username": "tenantuser",
            "ssh_public_key": "synthetic-test-key"
        }

        self.windows_identity = {
            "hostname": "windows-test",
            "username": "tenantuser"
        }

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

    def context(self, os_id):

        return {
            "owner_id": self.owner_id,
            "resources": get_template(os_id)["resources"].copy()
        }

    def registered(self, os_id):

        return {
            "sha256": get_template(os_id)["template_sha256"]
        }

    def linux_result(self):

        return {
            "hostname": self.identity["hostname"],
            "disk_path": "/test/instance.qcow2",
            "seed_path": "/test/seed.iso"
        }

    def windows_result(self):

        return {
            "computer_name": "WINDOWS-TEST",
            "disk_path": "/test/windows.qcow2",
            "seed_path": None,
            "firmware_code": "/test/OVMF_CODE.fd",
            "nvram_path": "/test/OVMF_VARS.fd",
            "tpm_state_path": None,
            "password": "SyntheticTestPassword123!"
        }

    def test_linux_method_dispatch(self):

        systems = {
            "ubuntu": "cloud_init",
            "linux-mint": "linux_firstboot",
            "freebsd": "freebsd_firstboot",
            "bedrock-linux": "bedrock_firstboot"
        }

        for os_id, method in systems.items():

            with self.subTest(os_id=os_id):

                with patch.object(
                    rp,
                    "load_registered_template",
                    return_value=self.registered(os_id)
                ), patch.object(
                    rp,
                    "prepare_test_instance",
                    return_value=self.linux_result()
                ) as prepare:

                    result = rp.prepare_registered_instance(
                        self.vm_id,
                        os_id,
                        self.identity,
                        self.context(os_id)
                    )

                    self.assertEqual(
                        result["provisioning_method"],
                        method
                    )

                    self.assertEqual(
                        result["owner_id"],
                        self.owner_id
                    )

                    prepare.assert_called_once()

    def test_registered_checksum_forwarded(self):

        registered = self.registered("ubuntu")

        with patch.object(
            rp,
            "load_registered_template",
            return_value=registered
        ), patch.object(
            rp,
            "prepare_test_instance",
            return_value=self.linux_result()
        ) as prepare:

            result = rp.prepare_registered_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                self.context("ubuntu")
            )

            self.assertEqual(
                prepare.call_args.kwargs["expected_checksum"],
                registered["sha256"]
            )

            self.assertEqual(
                result["template_sha256"],
                registered["sha256"]
            )

    def test_unregistered_template_rejected(self):

        with patch.object(
            rp,
            "load_registered_template",
            side_effect=FileNotFoundError
        ), patch.object(
            rp,
            "prepare_test_instance"
        ) as prepare:

            with self.assertRaises(FileNotFoundError):

                rp.prepare_registered_instance(
                    self.vm_id,
                    "ubuntu",
                    self.identity,
                    self.context("ubuntu")
                )

            prepare.assert_not_called()

    def test_invalid_owner_rejected(self):

        context = self.context("ubuntu")
        context["owner_id"] = "invalid-owner"

        with self.assertRaises(ValueError):

            rp.prepare_registered_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                context
            )

    def test_invalid_vm_id_rejected(self):

        with self.assertRaises(ValueError):

            rp.prepare_registered_instance(
                "../../unsafe",
                "ubuntu",
                self.identity,
                self.context("ubuntu")
            )

    def test_invalid_resource_allocation(self):

        context = self.context("ubuntu")
        context["resources"]["ram_mib"] = 128

        with self.assertRaises(ValueError):

            rp.prepare_registered_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                context
            )

    def test_unexpected_identity_fields_rejected(self):

        identity = self.identity.copy()
        identity["owner_id"] = str(uuid.uuid4())

        with self.assertRaises(ValueError):

            rp.prepare_registered_instance(
                self.vm_id,
                "ubuntu",
                identity,
                self.context("ubuntu")
            )

    def test_deferred_systems_rejected(self):

        systems = [
            "windows-11",
            "windows-server-2022-desktop",
            "windows-server-2022-core"
        ]

        for os_id in systems:

            with self.subTest(os_id=os_id):

                with self.assertRaises(ValueError):

                    rp.prepare_registered_instance(
                        self.vm_id,
                        os_id,
                        self.windows_identity,
                        self.context(os_id)
                    )

    def test_windows_dispatch_and_password_protection(self):

        sink = Mock()

        with patch.object(
            rp,
            "load_registered_template",
            return_value=self.registered("windows-10")
        ), patch.object(
            rp,
            "prepare_windows_test_vm",
            return_value=self.windows_result()
        ) as prepare:

            result = rp.prepare_registered_instance(
                self.vm_id,
                "windows-10",
                self.windows_identity,
                self.context("windows-10"),
                credential_sink=sink
            )

            prepare.assert_called_once()

            sink.assert_called_once_with(
                self.owner_id,
                self.vm_id,
                "SyntheticTestPassword123!"
            )

            self.assertNotIn("password", result)

            self.assertNotIn(
                "SyntheticTestPassword123!",
                str(result)
            )

            self.assertEqual(
                result["provisioning_method"],
                "windows_sysprep"
            )

    def test_windows_requires_credential_handler(self):

        with patch.object(
            rp,
            "prepare_windows_test_vm"
        ) as prepare:

            with self.assertRaises(ValueError):

                rp.prepare_registered_instance(
                    self.vm_id,
                    "windows-10",
                    self.windows_identity,
                    self.context("windows-10")
                )

            prepare.assert_not_called()

    def test_windows_credential_failure_cleanup(self):

        result = self.windows_result()

        disk = self.root / "disk.qcow2"
        nvram = self.root / "vars.fd"

        disk.touch()
        nvram.touch()

        result["disk_path"] = str(disk)
        result["nvram_path"] = str(nvram)

        sink = Mock(
            side_effect=RuntimeError("Delivery failed")
        )

        with patch.object(
            rp,
            "load_registered_template",
            return_value=self.registered("windows-10")
        ), patch.object(
            rp,
            "prepare_windows_test_vm",
            return_value=result
        ):

            with self.assertRaises(RuntimeError):

                rp.prepare_registered_instance(
                    self.vm_id,
                    "windows-10",
                    self.windows_identity,
                    self.context("windows-10"),
                    credential_sink=sink
                )

        self.assertFalse(disk.exists())
        self.assertFalse(nvram.exists())

    def test_production_deployment_disabled(self):

        with patch.object(
            rp,
            "load_registered_template",
            return_value=self.registered("ubuntu")
        ), patch.object(
            rp,
            "prepare_test_instance",
            return_value=self.linux_result()
        ):

            result = rp.prepare_registered_instance(
                self.vm_id,
                "ubuntu",
                self.identity,
                self.context("ubuntu")
            )

            self.assertTrue(result["test_only"])

            self.assertFalse(
                result["approved_for_deployment"]
            )


if __name__ == "__main__":
    unittest.main()