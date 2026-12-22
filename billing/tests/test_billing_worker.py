"""Tests: the periodic billing worker, admission, depletion and recovery."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from billing.billing_worker import (  # noqa: E402
    BillingWorker,
    RecordingNotifier,
    RecordingStopper,
)
from billing.event_consumer import EventConsumer  # noqa: E402
from billing.pricing import (  # noqa: E402
    MICROTOKENS_PER_CT,
    PricingPolicyStore,
    ResourceAllocation,
    make_v1_policy,
)
from billing.storage_interface import InMemoryStorage, SQLiteStorage  # noqa: E402
from billing.usage_tracker import UsageEvent, UsageTracker  # noqa: E402
from billing.wallet import ROLE_ADMIN, Actor, WalletService  # noqa: E402

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
VM = ResourceAllocation(cpu=Decimal(4), ram_mib=8192, disk_gib=80)
CONTAINER = ResourceAllocation(cpu=Decimal(2), ram_mib=2048, disk_gib=10)
ADMIN = Actor(ROLE_ADMIN, "admin-1")


class Harness:
    """Small fixture: one wallet, one tracker, a fake clock, one worker."""

    def __init__(self, storage=None, initial_ct=1000, policies=None):
        self.now = T0
        self.storage = storage or InMemoryStorage()
        self.wallets = WalletService(self.storage, policy_store=policies, clock=lambda: self.now)
        self.wallets.create_wallet(
            "userA", initial_microtokens=int(Decimal(initial_ct) * MICROTOKENS_PER_CT)
        )
        self.policies = self.wallets.policies
        self.tracker = UsageTracker(self.storage, policies=self.policies)
        self.consumer = EventConsumer(self.storage, self.tracker)
        self.notifier = RecordingNotifier()
        self.stopper = RecordingStopper()
        self.worker = BillingWorker(
            self.storage,
            self.wallets,
            self.tracker,
            policies=self.policies,
            clock=lambda: self.now,
            notifier=self.notifier,
            stopper=self.stopper,
        )

    def start(self, rid="vm1", rtype="vm", alloc=VM, at=None, seq=1, owner="userA"):
        at = at or self.now
        self.consumer.consume(
            UsageEvent(
                event_id=f"start-{rid}",
                owner_id=owner,
                resource_id=rid,
                resource_type=rtype,
                event_type="start",
                occurred_at=at,
                state_before=None,
                state_after="running",
                allocation=alloc,
                sequence=seq,
            )
        )

    def change(self, kind, rid="vm1", rtype="vm", alloc=VM, before="running", after="stopped", at=None, seq=2):
        at = at or self.now
        self.consumer.consume(
            UsageEvent(
                event_id=f"{kind}-{rid}-{at.timestamp()}",
                owner_id="userA",
                resource_id=rid,
                resource_type=rtype,
                event_type=kind,
                occurred_at=at,
                state_before=before,
                state_after=after,
                allocation=alloc,
                sequence=seq,
            )
        )

    def tick(self, seconds=60, times=1):
        reports = []
        for _ in range(times):
            self.now = self.now + timedelta(seconds=seconds)
            reports.append(self.worker.run_once())
        return reports

    def charged_ct(self, owner="userA"):
        return Decimal(self.wallets.spending_summary(owner)["charged_ct"])

    def balance_ct(self, owner="userA"):
        return self.wallets.get_balance(owner).balance_ct


class ExactChargeTests(unittest.TestCase):
    def test_three_hours_of_vm_costs_exactly_sixty_ct(self):
        h = Harness()
        h.start()
        h.tick(times=180)
        self.assertEqual(h.charged_ct(), Decimal("60"))
        self.assertEqual(h.balance_ct(), Decimal("940"))

    def test_container_example_hourly_rate(self):
        h = Harness()
        h.start(rid="ct1", rtype="container", alloc=CONTAINER)
        h.tick(times=60)
        self.assertEqual(h.charged_ct(), Decimal("3.2"))

    def test_single_tick_uses_real_elapsed_time(self):
        h = Harness()
        h.start()
        h.tick(seconds=17, times=1)
        # 17 seconds of 20 CT/h = 0.094444 CT (rounded once at the end)
        self.assertEqual(h.charged_ct(), Decimal("0.094444"))

    def test_stopped_vm_bills_storage_only(self):
        h = Harness()
        h.start()
        h.tick(times=60)  # 1 h running = 20 CT
        h.change("stop", before="running", after="stopped")
        h.tick(times=60)  # 1 h stopped = 80 GiB * 0.05 = 4 CT
        self.assertEqual(h.charged_ct(), Decimal("24"))

    def test_paused_keeps_compute_charge(self):
        h = Harness()
        h.start()
        h.tick(times=30)
        h.change("pause", before="running", after="paused")
        h.tick(times=30)
        self.assertEqual(h.charged_ct(), Decimal("20"))

    def test_delete_releases_storage(self):
        h = Harness()
        h.start()
        h.tick(times=60)
        h.change("delete", before="running", after="deleted")
        h.tick(times=600)
        self.assertEqual(h.charged_ct(), Decimal("20"))

    def test_two_resources_are_charged_independently(self):
        h = Harness()
        h.start(rid="vm1", rtype="vm", alloc=VM)
        h.start(rid="ct1", rtype="container", alloc=CONTAINER, seq=1)
        h.tick(times=60)
        summary = h.wallets.spending_summary("userA")
        self.assertEqual(summary["charge_by_resource"]["vm1"], "20")
        self.assertEqual(summary["charge_by_resource"]["ct1"], "3.2")


class IdempotencyAndRecoveryTests(unittest.TestCase):
    def test_repeated_tick_without_clock_advance_does_not_double_charge(self):
        h = Harness()
        h.start()
        h.tick(times=60)
        first = h.charged_ct()
        h.worker.run_once(now=h.now)  # same instant again
        h.worker.run_once(now=h.now)
        self.assertEqual(h.charged_ct(), first)

    def test_worker_restart_does_not_recharge(self):
        storage = SQLiteStorage(":memory:")
        h = Harness(storage=storage)
        h.start()
        h.tick(times=30)
        charged = h.charged_ct()
        # New worker over the same durable store, same cursor.
        restarted = BillingWorker(
            storage, h.wallets, UsageTracker(storage, policies=h.policies),
            policies=h.policies, clock=lambda: h.now, notifier=h.notifier, stopper=h.stopper,
        )
        restarted.run_once(now=h.now)
        self.assertEqual(h.charged_ct(), charged)

    def test_replayed_usage_event_is_ignored(self):
        h = Harness()
        h.start()
        h.tick(times=10)
        charged = h.charged_ct()
        h.start()  # duplicate event id
        h.tick(times=10)
        self.assertEqual(h.charged_ct(), charged + Decimal("3.333333"))


class DepletionTests(unittest.TestCase):
    def test_balance_never_goes_negative_and_arrears_are_recorded(self):
        h = Harness(initial_ct=10)
        h.start()
        h.tick(times=120)  # 2 h at 20 CT/h = 40 CT, wallet only holds 10
        self.assertEqual(h.balance_ct(), Decimal("0"))
        summary = h.wallets.spending_summary("userA")
        self.assertEqual(summary["charged_ct"], "10")
        self.assertEqual(summary["outstanding_arrears_ct"], "30")
        self.assertTrue(h.wallets.reconcile("userA")["ok"])

    def test_depletion_requests_graceful_stop_and_revokes_sessions(self):
        h = Harness(initial_ct=5)
        h.start()
        h.tick(times=60)
        self.assertEqual(h.stopper.stopped[0]["resource_id"], "vm1")
        self.assertEqual(h.stopper.revoked[0]["resource_id"], "vm1")
        self.assertIn("depleted", [e["kind"] for e in h.notifier.events])

    def test_failed_stop_is_escalated_not_hidden(self):
        h = Harness(initial_ct=5)
        h.stopper.succeed = False
        h.start()
        report = h.tick(times=60)[-1]
        self.assertIn("stop_failed", [e["kind"] for e in h.notifier.events])
        self.assertTrue(any(e.get("error") == "stop_failed" for e in report.errors))

    def test_admission_rejects_when_balance_too_low(self):
        h = Harness(initial_ct=5)
        decision = h.worker.admit("userA", "vm", VM)
        self.assertFalse(decision["admitted"])
        self.assertEqual(decision["reason"], "insufficient_credit")
        self.assertGreater(decision["shortfall_microtokens"], 0)

    def test_admission_accepts_with_enough_credit(self):
        h = Harness()
        decision = h.worker.admit("userA", "container", CONTAINER)
        self.assertTrue(decision["admitted"])
        self.assertEqual(decision["required_microtokens"], 3_200_000)

    def test_depleted_account_is_blocked_for_new_compute(self):
        h = Harness(initial_ct=5)
        h.start()
        h.tick(times=60)
        decision = h.worker.admit("userA", "vm", VM)
        self.assertFalse(decision["admitted"])
        self.assertEqual(decision["reason"], "account_depleted")
        h.wallets.add_credits("userA", "100", actor=ADMIN, reason="top up")
        h.worker.clear_depletion("userA")
        self.assertTrue(h.worker.admit("userA", "vm", VM)["admitted"])

    def test_low_balance_notification(self):
        h = Harness(initial_ct=60)
        h.start()
        h.tick(times=60)
        self.assertIn("low_balance", [e["kind"] for e in h.notifier.events])


class PricingVersionTests(unittest.TestCase):
    def test_interval_split_across_price_change_uses_each_version(self):
        policies = PricingPolicyStore()
        policies.add(make_v1_policy())
        from billing.pricing import ResourceRates

        v2 = make_v1_policy(version="v2", effective_from=T0 + timedelta(hours=1))
        v2 = type(v2)(
            version="v2",
            effective_from=v2.effective_from,
            rates={
                "vm": ResourceRates(
                    resource_type="vm",
                    cpu_ct_per_hour=Decimal("4"),
                    ram_ct_per_gib_hour=Decimal("1"),
                    storage_ct_per_gib_hour=Decimal("0.05"),
                ),
                "container": policies.get("v1").rates["container"],
            },
        )
        policies.add(v2)
        h = Harness(policies=policies)
        h.start()
        h.tick(times=120)  # 1 h at 20 CT/h, 1 h at 28 CT/h (v2: 4 CT/vCPU)
        self.assertEqual(h.charged_ct(), Decimal("48"))
        versions = h.wallets.spending_summary("userA")["pricing_versions"]
        self.assertEqual(versions, ["v1", "v2"])

    def test_historical_charges_are_not_rewritten(self):
        h = Harness()
        h.start()
        h.tick(times=60)
        before = [e.as_dict() for e in h.storage.list_ledger_entries()[:5]]
        h.tick(times=60)
        after = [e.as_dict() for e in h.storage.list_ledger_entries()[:5]]
        self.assertEqual(before, after)
        self.assertEqual(before[0]["entry_type"], "grant")


class ConcurrencyTests(unittest.TestCase):
    def test_two_workers_on_one_wallet_do_not_overdraw(self):
        storage = InMemoryStorage()
        h = Harness(storage=storage, initial_ct=30)
        h.start()
        h.start(rid="ct1", rtype="container", alloc=CONTAINER)
        second_worker = BillingWorker(
            storage, h.wallets, UsageTracker(storage, policies=h.policies),
            policies=h.policies, clock=lambda: h.now, notifier=h.notifier, stopper=h.stopper,
        )
        h.tick(times=60)
        second_worker.run_once(now=h.now)
        self.assertGreaterEqual(h.wallets.get_balance("userA").balance_ct, Decimal("0"))
        self.assertTrue(h.wallets.reconcile("userA")["ok"])

    def test_ledger_and_wallet_stay_consistent_over_many_ticks(self):
        h = Harness()
        h.start()
        h.start(rid="ct1", rtype="container", alloc=CONTAINER)
        h.tick(times=240)
        report = h.wallets.reconcile("userA")
        self.assertTrue(report["ok"])
        self.assertEqual(report["difference_microtokens"], 0)


if __name__ == "__main__":
    unittest.main()
