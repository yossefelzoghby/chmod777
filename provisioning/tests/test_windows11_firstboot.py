import uuid
import unittest
from unittest.mock import patch

from provisioning.windows import manager
from provisioning.windows.identity import generate_windows_identity


class Windows11Tests(unittest.TestCase):

    def test_security_requirements(self):
        vm = generate_windows_identity(
            str(uuid.uuid4()), "windows-11", "WIN11-TEST", "tenanttest"
        )
        self.assertTrue(vm["secure_boot"])
        self.assertTrue(vm["tpm"])
        self.assertEqual(vm["tpm_version"], "2.0")

    @patch.object(manager, "create_windows_seed")
    @patch.object(manager, "inject_windows_answer")
    @patch.object(manager, "prepare_windows_tpm")
    @patch.object(manager, "prepare_windows_firmware")
    def test_offline_injection(self, firmware, tpm, inject, seed):
        firmware.return_value = {
            "firmware_code": "/code.fd",
            "nvram_path": "/vars.fd",
            "secure_boot": True
        }

        tpm.return_value = {
            "tpm_required": True,
            "tpm_version": "2.0",
            "state_path": "/tpm"
        }

        result = manager.prepare_windows_instance(
            str(uuid.uuid4()),
            "windows-11",
            "WIN11-TEST",
            "tenanttest",
            disk_path="/instance.qcow2"
        )

        inject.assert_called_once()
        seed.assert_not_called()

        self.assertEqual(inject.call_args.kwargs["os_id"], "windows-11")
        self.assertTrue(result["secure_boot"])
        self.assertTrue(result["tpm_required"])
        self.assertIsNone(result["seed_path"])
        self.assertFalse(result["approved_for_deployment"])
