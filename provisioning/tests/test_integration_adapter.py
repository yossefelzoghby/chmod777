
import unittest
from unittest.mock import patch, Mock

from provisioning.integration_adapter import (
    ProvisioningAdapter,
    list_public_templates,
    DEFERRED_SYSTEMS
)


class TestIntegrationAdapter(unittest.TestCase):

    def setUp(self):
        self.adapter = ProvisioningAdapter()

    def test_public_catalog(self):

        templates = list_public_templates()

        self.assertEqual(len(templates), 13)

        ids = {template["id"] for template in templates}

        self.assertEqual(len(ids), 13)

        deferred = {
            template["id"]
            for template in templates
            if template["deferred"]
        }

        self.assertEqual(deferred, DEFERRED_SYSTEMS)

    def test_included_catalog_scope(self):

        templates = list_public_templates(
            include_excluded=False
        )

        self.assertEqual(len(templates), 11)

        for template in templates:
            self.assertEqual(
                template["scope_status"], "included"
            )
            self.assertFalse(template["excluded"])
            self.assertFalse(template["available"])


    def test_excluded_catalog_scope(self):

        excluded = [
            template
            for template in list_public_templates()
            if template["excluded"]
        ]

        self.assertEqual(len(excluded), 2)

        self.assertEqual(
            {t["id"] for t in excluded},
            DEFERRED_SYSTEMS
        )

        for template in excluded:
            self.assertEqual(
                template["scope_status"], "excluded"
            )
            self.assertFalse(template["available"])
            self.assertFalse(
                template["configured_access_methods"]["ssh"]
            )
            self.assertFalse(
                template["configured_access_methods"]["vnc"]
            )


    def test_public_access_verification_metadata(self):

        templates = {
            template["id"]: template
            for template in list_public_templates()
        }

        self.assertEqual(
            templates["ubuntu"]
            ["local_access_verification"]["vnc"],
            "locally_verified"
        )

        self.assertEqual(
            templates["windows-10"]
            ["local_access_verification"]["ssh"],
            "not_configured"
        )

        for template in templates.values():

            self.assertFalse(
                template["production_access_verified"]
            )


    def test_invalid_scope_option_rejected(self):

        for value in (None, 1, "false", []):

            with self.assertRaises(ValueError):
                list_public_templates(
                    include_excluded=value
                )


    def test_public_metadata_protection(self):

        forbidden_fields = {
            "disk_path",
            "seed_path",
            "master_path",
            "template_path",
            "template_sha256",
            "password",
            "desktop_password",
            "desktop_password_hash",
            "ssh_private_key",
            "owner_id"
        }

        for template in list_public_templates():

            with self.subTest(os_id=template["id"]):

                self.assertFalse(
                    forbidden_fields.intersection(template)
                )

                self.assertFalse(template["available"])

                self.assertFalse(
                    template["approved_for_deployment"]
                )

                self.assertFalse(
                    template["production_access_verified"]
                )

    def test_production_validation_disabled(self):

        for template in list_public_templates():

            self.assertFalse(
                self.adapter.validate_template(template["id"])
            )

        self.assertFalse(
            self.adapter.validate_template("unknown-os")
        )

    @patch(
        "provisioning.integration_adapter.load_registered_template"
    )
    def test_deferred_templates_rejected(self, loader):

        for os_id in DEFERRED_SYSTEMS:

            self.assertFalse(
                self.adapter.validate_development_template(os_id)
            )

        loader.assert_not_called()

    @patch(
        "provisioning.integration_adapter.load_registered_template"
    )
    def test_registered_template_validation(self, loader):

        loader.return_value = {
            "os_id": "ubuntu",
            "approved_for_deployment": False
        }

        self.assertTrue(
            self.adapter.validate_development_template("ubuntu")
        )

        loader.assert_called_once_with("ubuntu")

    @patch(
        "provisioning.integration_adapter.load_registered_template"
    )
    def test_registry_failure_rejected(self, loader):

        for error in (
            ValueError("Unknown OS"),
            FileNotFoundError("Missing master"),
            PermissionError("Permission denied"),
            RuntimeError("Registry validation failed")
        ):

            with self.subTest(error=type(error).__name__):

                loader.side_effect = error

                self.assertFalse(
                    self.adapter.validate_development_template(
                        "ubuntu"
                    )
                )

    @patch(
        "provisioning.integration_adapter.prepare_instance"
    )
    def test_development_instance_dispatch(self, prepare):

        vm_id = "12345678-1234-4234-8234-123456789abc"

        identity = {
            "hostname": "test-vm",
            "username": "tenant"
        }

        context = {
            "owner_id": "87654321-4321-4321-8321-cba987654321",
            "resources": {
                "vcpu": 2,
                "ram_mib": 4096,
                "disk_gib": 30
            }
        }

        sink = Mock()

        prepare.return_value = {
            "status": "prepared",
            "test_only": True,
            "approved_for_deployment": False
        }

        result = self.adapter.prepare_development_instance(
            vm_id,
            "ubuntu",
            identity,
            context,
            credential_sink=sink
        )

        prepare.assert_called_once_with(
            vm_id=vm_id,
            os_id="ubuntu",
            identity_config=identity,
            trusted_context=context,
            development=True,
            credential_sink=sink
        )

        self.assertEqual(result["status"], "prepared")
        self.assertTrue(result["test_only"])
        self.assertFalse(result["approved_for_deployment"])

    @patch(
        "provisioning.integration_adapter.prepare_instance"
    )
    def test_deferred_provisioning_rejected(self, prepare):

        for os_id in DEFERRED_SYSTEMS:

            with self.assertRaises(ValueError):

                self.adapter.prepare_development_instance(
                    "test-vm",
                    os_id,
                    {},
                    {}
                )

        prepare.assert_not_called()

    @patch(
        "provisioning.integration_adapter.prepare_instance"
    )
    def test_provisioning_failure_propagated(self, prepare):

        prepare.side_effect = ValueError(
            "Invalid provisioning request"
        )

        with self.assertRaises(ValueError):

            self.adapter.prepare_development_instance(
                "test-vm",
                "ubuntu",
                {},
                {}
            )


if __name__ == "__main__":
    unittest.main()
