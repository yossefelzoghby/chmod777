
import unittest

from provisioning.catalog_manager import (
    load_catalog,
    list_templates,
    get_template,
    is_available,
    validate_profile
)


class TestCatalogManager(unittest.TestCase):

    def test_load_catalog(self):
        catalog = load_catalog()
        self.assertIn("templates", catalog)
        self.assertEqual(catalog["schema_version"], 1)

    def test_total_operating_systems(self):
        self.assertEqual(len(list_templates()), 13)

    def test_unique_os_ids(self):
        templates = list_templates()
        ids = [template["os_id"] for template in templates]
        self.assertEqual(len(ids), len(set(ids)))

    def test_get_ubuntu(self):
        template = get_template("ubuntu")
        self.assertEqual(template["name"], "Ubuntu")
        self.assertEqual(template["family"], "linux")

    def test_unknown_os(self):
        with self.assertRaises(ValueError):
            get_template("invalid-os")

    def test_available_templates(self):
        self.assertEqual(list_templates(available_only=True), [])

    def test_template_availability(self):
        self.assertFalse(is_available("ubuntu"))

    def test_valid_profile(self):
        result = validate_profile("ubuntu", {
            "vcpu": 2,
            "ram_mib": 4096,
            "disk_gib": 30
        })

        self.assertTrue(result["valid"])
        self.assertEqual(result["errors"], [])

    def test_insufficient_resources(self):
        result = validate_profile("ubuntu", {
            "vcpu": 1,
            "ram_mib": 1024,
            "disk_gib": 10
        })

        self.assertFalse(result["valid"])
        self.assertEqual(len(result["errors"]), 3)

    def test_negative_resources(self):
        result = validate_profile("ubuntu", {
            "vcpu": -2,
            "ram_mib": -4096,
            "disk_gib": -30
        })

        self.assertFalse(result["valid"])

    def test_missing_resources(self):
        result = validate_profile("ubuntu", {})
        self.assertFalse(result["valid"])

    def test_invalid_resource_types(self):
        result = validate_profile("ubuntu", {
            "vcpu": "2",
            "ram_mib": True,
            "disk_gib": 30.5
        })

        self.assertFalse(result["valid"])
        self.assertEqual(len(result["errors"]), 3)

    def test_windows_11_security(self):
        template = get_template("windows-11")

        self.assertEqual(template["firmware"], "uefi")
        self.assertTrue(template["tpm"])
        self.assertEqual(template["tpm_version"], "2.0")
        self.assertTrue(template["secure_boot"])

    def test_windows_server_core(self):
        template = get_template("windows-server-2022-core")
        self.assertFalse(template["desktop"])

    def test_windows_10_legacy_status(self):
        template = get_template("windows-10")

        self.assertEqual(
            template["security_status"],
            "legacy_restricted"
        )


if __name__ == "__main__":
    unittest.main()
