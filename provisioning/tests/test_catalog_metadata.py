import json
import re
import unittest
from pathlib import Path

from provisioning.catalog_manager import get_template


REPORTS = {
    "ubuntu": "ubuntu-desktop.json",
    "debian": "debian.json",
    "centos-stream": "centos-stream.json",
    "rocky-linux": "rocky-linux.json",
    "fedora": "fedora.json",
    "linux-mint": "linux-mint.json",
    "arch-linux": "arch-linux.json",
    "freebsd": "freebsd.json",
    "bedrock-linux": "bedrock-linux.json",
    "windows-10": "windows-10.json",
    "windows-11": "windows-11.json"
}


ROOT = Path(__file__).resolve().parents[1]


class TestCatalogMetadata(unittest.TestCase):

    def test_final_scope_metadata(self):

        from provisioning.catalog_manager import list_templates

        templates = list_templates()

        included = [
            t for t in templates
            if t["scope_status"] == "included"
        ]

        excluded = [
            t for t in templates
            if t["scope_status"] == "excluded"
        ]

        self.assertEqual(len(included), 11)
        self.assertEqual(len(excluded), 2)

        self.assertEqual(
            {t["os_id"] for t in excluded},
            {
                "windows-server-2022-desktop",
                "windows-server-2022-core"
            }
        )


    def test_hardware_profile_metadata(self):

        for os_id in REPORTS:

            template = get_template(os_id)

            self.assertEqual(
                template["disk_model"], "virtio-blk"
            )

            self.assertEqual(
                template["network_model"], "virtio-net"
            )

            self.assertEqual(
                template["hardware_profile_status"],
                "proposed_unverified"
            )


    def test_logo_references(self):

        for os_id in REPORTS:

            template = get_template(os_id)

            self.assertEqual(
                template["logo_reference"],
                f"os:{os_id}"
            )


    def test_support_evidence(self):

        for os_id in REPORTS:

            template = get_template(os_id)

            self.assertTrue(
                template["support_source"].startswith("https://")
            )

            self.assertEqual(
                template["support_reviewed_at"],
                "2026-12-22"
            )

            self.assertNotEqual(
                template["support_status"],
                "requires_release_support_review"
            )


    def test_windows_report_date_accuracy(self):

        for os_id in ("windows-10", "windows-11"):

            template = get_template(os_id)

            self.assertIsNone(template["last_tested_date"])

            self.assertIsNotNone(
                template["verification_report_recorded_date"]
            )


    def test_final_public_metadata(self):

        from provisioning.integration_adapter import (
            list_public_templates
        )

        templates = list_public_templates(
            include_excluded=False
        )

        self.assertEqual(len(templates), 11)

        for template in templates:

            self.assertEqual(
                template["disk_model"], "virtio-blk"
            )

            self.assertEqual(
                template["network_model"], "virtio-net"
            )

            self.assertTrue(template["support_source"])

            self.assertFalse(template["available"])
            self.assertFalse(
                template["approved_for_deployment"]
            )


    def test_required_metadata(self):
        fields = {
            "architecture",
            "description",
            "template_format",
            "template_reference",
            "template_sha256",
            "verified_version",
            "verification_status",
            "verification_reference",
            "last_tested_date",
            "minimum_resources",
            "recommended_resources",
            "support_status",
            "firmware_verification",
            "approved_for_deployment"
        }

        for os_id in REPORTS:
            with self.subTest(os_id=os_id):
                template = get_template(os_id)
                self.assertTrue(fields <= template.keys())

    def test_checksum_matches_report(self):
        for os_id, filename in REPORTS.items():

            with self.subTest(os_id=os_id):

                template = get_template(os_id)

                report = json.loads(
                    (ROOT / "verification" / filename)
                    .read_text()
                )

                checksum = template["template_sha256"]

                self.assertIsNotNone(
                    re.fullmatch(r"[a-f0-9]{64}", checksum)
                )

                self.assertEqual(
                    checksum,
                    (
                    report["master"]
                    if os_id == "windows-11"
                    else report["template"]
                )["sha256"].lower()
                )

                self.assertEqual(report["os_id"], os_id)

                self.assertEqual(
                    template["verification_reference"],
                    f"verification/{filename}"
                )

    def test_template_reference(self):
        for os_id in REPORTS:
            with self.subTest(os_id=os_id):

                template = get_template(os_id)

                self.assertEqual(
                    template["template_reference"],
                    f"{os_id}.qcow2"
                )

                self.assertEqual(
                    template["template_format"], "qcow2"
                )

                self.assertEqual(
                    template["architecture"], "x86_64"
                )

    def test_resource_profiles(self):
        for os_id in REPORTS:
            with self.subTest(os_id=os_id):

                template = get_template(os_id)

                for field in ("vcpu", "ram_mib", "disk_gib"):

                    minimum = template["minimum_resources"][field]

                    recommended = (
                        template["recommended_resources"][field]
                    )

                    self.assertIs(type(minimum), int)
                    self.assertIs(type(recommended), int)
                    self.assertGreater(minimum, 0)
                    self.assertGreaterEqual(recommended, minimum)

                    self.assertEqual(
                        minimum,
                        template["resources"][field]
                    )

    def test_production_approval_disabled(self):
        for os_id in REPORTS:
            with self.subTest(os_id=os_id):

                template = get_template(os_id)

                self.assertIs(template["available"], False)
                self.assertIs(
                    template["approved_for_deployment"], False
                )

                self.assertEqual(
                    template["production_access_verified"],
                    {"ssh": False, "vnc": False}
                )

    def test_known_compatibility_restrictions(self):

        windows = get_template("windows-10")

        self.assertEqual(
            windows["security_status"], "legacy_restricted"
        )

        self.assertEqual(
            windows["support_status"], "legacy_restricted"
        )

        ubuntu = get_template("ubuntu")

        self.assertEqual(
            ubuntu["firmware_verification"], "locally_verified"
        )


if __name__ == "__main__":
    unittest.main()
