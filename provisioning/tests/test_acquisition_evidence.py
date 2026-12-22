import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestAcquisitionEvidence(unittest.TestCase):

    def setUp(self):
        self.catalog = json.loads(
            (ROOT / "os_catalog.json").read_text()
        )

        self.evidence = json.loads(
            (ROOT / "acquisition_evidence.json").read_text()
        )

        self.records = self.evidence["records"]

    def test_included_operating_systems(self):

        expected = {
            template["os_id"]
            for template in self.catalog["templates"]
            if template["scope_status"] == "included"
        }

        self.assertEqual(len(self.records), 11)

        self.assertEqual(
            {record["os_id"] for record in self.records},
            expected
        )

    def test_verification_report_references(self):

        for record in self.records:

            report = json.loads(
                (ROOT / record["verification_reference"]).read_text()
            )

            self.assertEqual(
                report["os_id"],
                record["os_id"]
            )

    def test_signature_claim_consistency(self):

        for record in self.records:

            report = json.loads(
                (ROOT / record["verification_reference"]).read_text()
            )

            source = report.get(
                "source",
                report.get("installation_media", {})
            )

            expected = any(
                source.get(field) is True
                for field in (
                    "signature_verified",
                    "independent_signature_verified"
                )
            )

            self.assertEqual(
                record["signature_verified"],
                expected
            )

    def test_production_approval_disabled(self):

        self.assertFalse(
            self.evidence["production_deployment_enabled"]
        )

        for record in self.records:

            self.assertFalse(
                record["approved_for_deployment"]
            )


if __name__ == "__main__":
    unittest.main()
