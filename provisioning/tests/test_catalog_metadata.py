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
            ubuntu["firmware_verification"], "unverified"
        )


if __name__ == "__main__":
    unittest.main()
