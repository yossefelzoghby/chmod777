"""Tests: pricing arithmetic, the brief's worked examples, version freezing."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from billing.pricing import (  # noqa: E402
    MICROTOKENS_PER_CT,
    PricingPolicyStore,
    ResourceAllocation,
    default_policy_store,
    make_v1_policy,
)

VM = ResourceAllocation(cpu=Decimal("4"), ram_mib=8192, disk_gib=80)
CONTAINER = ResourceAllocation(cpu=Decimal("2"), ram_mib=2048, disk_gib=10)


class PricingExampleTests(unittest.TestCase):
    def setUp(self):
        self.policy = make_v1_policy()

    def test_vm_hourly_rate_matches_brief_example(self):
        self.assertEqual(
            self.policy.hourly_rate_ct("vm", VM, "running"), Decimal("20")
        )

    def test_vm_three_hours_is_sixty_ct(self):
        charged = self.policy.charge_microtokens("vm", VM, "running", Decimal(3 * 3600))
        self.assertEqual(charged, 60 * MICROTOKENS_PER_CT)

    def test_container_hourly_rate_matches_brief_example(self):
        self.assertEqual(
            self.policy.hourly_rate_ct("container", CONTAINER, "running"),
            Decimal("3.2"),
        )
        charged = self.policy.charge_microtokens(
            "container", CONTAINER, "running", Decimal(3600)
        )
        self.assertEqual(charged, 3_200_000)

    def test_stopped_vm_charges_storage_only(self):
        # 80 GiB * 0.05 CT/GiB/h = 4 CT/h
        self.assertEqual(
            self.policy.hourly_rate_ct("vm", VM, "stopped"), Decimal("4")
        )
        self.assertEqual(
            self.policy.hourly_rate_ct("vm", VM, "deleted"), Decimal("0")
        )

    def test_paused_keeps_compute_reservation(self):
        self.assertEqual(
            self.policy.hourly_rate_ct("vm", VM, "paused"),
            self.policy.hourly_rate_ct("vm", VM, "running"),
        )

    def test_fractional_hour_is_prorated(self):
        # 90 minutes of a 20 CT/h VM = 30 CT
        charged = self.policy.charge_microtokens("vm", VM, "running", Decimal(5400))
        self.assertEqual(charged, 30 * MICROTOKENS_PER_CT)
        # 10 minutes of a 3.2 CT/h container = 0.533333 CT -> 533333 uCT
        charged = self.policy.charge_microtokens(
            "container", CONTAINER, "running", Decimal(600)
        )
        self.assertEqual(charged, 533333)

    def test_rounding_is_half_up_to_one_microtoken(self):
        alloc = ResourceAllocation(cpu=Decimal("1"), ram_mib=0, disk_gib=0)
        # 1 CT/h for 1 second = 277.777... uCT -> 278
        self.assertEqual(
            self.policy.charge_microtokens("container", alloc, "running", Decimal(1)),
            278,
        )

    def test_zero_seconds_costs_nothing(self):
        self.assertEqual(
            self.policy.charge_microtokens("vm", VM, "running", Decimal(0)), 0
        )


class PolicyVersionTests(unittest.TestCase):
    def test_version_cannot_be_rewritten(self):
        store = PricingPolicyStore()
        policy = make_v1_policy()
        store.add(policy)
        changed = make_v1_policy(version="v1")
        changed = type(policy)(
            version="v1",
            effective_from=policy.effective_from,
            rates={
                **policy.rates,
                "vm": policy.rates["vm"].__class__(
                    resource_type="vm",
                    cpu_ct_per_hour=Decimal("99"),
                    ram_ct_per_gib_hour=Decimal("1"),
                    storage_ct_per_gib_hour=Decimal("0.05"),
                ),
            },
        )
        with self.assertRaises(ValueError):
            store.add(changed)

    def test_for_time_picks_effective_version(self):
        store = default_policy_store()
        v2 = make_v1_policy(
            version="v2",
            effective_from=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
        store.add(v2)
        before = store.for_time(datetime(2026, 5, 31, 23, 0, tzinfo=timezone.utc))
        after = store.for_time(datetime(2026, 6, 1, 0, 1, tzinfo=timezone.utc))
        self.assertEqual(before.version, "v1")
        self.assertEqual(after.version, "v2")

    def test_unknown_version_raises(self):
        with self.assertRaises(KeyError):
            default_policy_store().get("v99")


if __name__ == "__main__":
    unittest.main()
