"""Tests: wallet authorisation, the one-time grant, idempotency, reconciliation."""

import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from billing.ledger import LedgerError  # noqa: E402
from billing.pricing import MICROTOKENS_PER_CT, ResourceAllocation  # noqa: E402
from billing.storage_interface import InMemoryStorage, SQLiteStorage  # noqa: E402
from billing.wallet import (  # noqa: E402
    ROLE_ADMIN,
    ROLE_USER,
    ROLE_WORKER,
    Actor,
    AuthorizationError,
    InsufficientCredit,
    WalletError,
    WalletService,
    ct_to_micro,
)

ADMIN = Actor(ROLE_ADMIN, "admin-1")
WORKER = Actor(ROLE_WORKER, "worker-1")
USER = Actor(ROLE_USER, "user-1")


def fixed_clock(moment=None):
    moment = moment or datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    state = {"now": moment}
    return state, (lambda: state["now"])


class GrantTests(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryStorage()
        self.clock_state, self.clock = fixed_clock()
        self.wallets = WalletService(self.storage, clock=self.clock)

    def test_initial_credit_is_1000_ct(self):
        self.wallets.create_wallet("userA")
        self.assertEqual(
            self.wallets.get_balance("userA").balance_microtokens, 1000 * MICROTOKENS_PER_CT
        )

    def test_initial_credit_cannot_be_granted_twice(self):
        self.wallets.create_wallet("userA")
        self.wallets.create_wallet("userA")
        balance = self.wallets.get_balance("userA").balance_microtokens
        self.assertEqual(balance, 1000 * MICROTOKENS_PER_CT)
        entries = self.storage.list_ledger_entries()
        self.assertEqual(len([e for e in entries if e.entry_type.value == "grant"]), 1)

    def test_ledger_and_wallet_agree(self):
        self.wallets.create_wallet("userA")
        self.assertTrue(self.wallets.reconcile("userA")["ok"])

    def test_balance_never_negative(self):
        self.wallets.create_wallet("userA")
        with self.assertRaises(InsufficientCredit):
            self.wallets.deduct_credits(
                "userA",
                amount_microtokens=2000 * MICROTOKENS_PER_CT,
                actor=WORKER,
                reason="too much",
                idempotency_key="charge:over",
            )
        self.assertEqual(
            self.wallets.get_balance("userA").balance_microtokens,
            1000 * MICROTOKENS_PER_CT,
        )


class AuthorisationTests(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryStorage()
        self.wallets = WalletService(self.storage)
        self.wallets.create_wallet("userA")

    def test_user_cannot_add_credits(self):
        with self.assertRaises(AuthorizationError):
            self.wallets.add_credits("userA", "50", actor=USER, reason="cheat")

    def test_admin_can_add_credits(self):
        self.wallets.add_credits("userA", "50", actor=ADMIN, reason="support credit")
        self.assertEqual(self.wallets.get_balance("userA").balance_ct, Decimal("1050"))

    def test_admin_cannot_debit_as_worker(self):
        with self.assertRaises(AuthorizationError):
            self.wallets.deduct_credits(
                "userA",
                amount_microtokens=1000,
                actor=ADMIN,
                reason="not a worker",
                idempotency_key="k1",
            )

    def test_user_cannot_debit(self):
        with self.assertRaises(AuthorizationError):
            self.wallets.deduct_credits(
                "userA",
                amount_microtokens=1000,
                actor=USER,
                reason="not a worker",
                idempotency_key="k2",
            )

    def test_adjustment_requires_reason_and_is_audited(self):
        with self.assertRaises(WalletError):
            self.wallets.adjust("userA", "-10", actor=ADMIN, reason="")
        self.wallets.adjust("userA", "-10", actor=ADMIN, reason="goodwill correction")
        actions = [r["action"] for r in self.wallets.audit.records()]
        self.assertIn("adjustment", actions)

    def test_frozen_wallet_blocks_charges(self):
        from billing.wallet import WalletFrozen

        self.wallets.set_frozen("userA", True, actor=ADMIN, reason="fraud hold")
        with self.assertRaises(WalletFrozen):
            self.wallets.deduct_credits(
                "userA",
                amount_microtokens=1000,
                actor=WORKER,
                reason="usage",
                idempotency_key="k3",
            )


class IdempotencyTests(unittest.TestCase):
    def test_repeated_charge_key_is_applied_once(self):
        storage = InMemoryStorage()
        wallets = WalletService(storage)
        wallets.create_wallet("userA")
        for _ in range(3):
            wallets.deduct_credits(
                "userA",
                amount_microtokens=5 * MICROTOKENS_PER_CT,
                actor=WORKER,
                reason="usage",
                idempotency_key="charge:vm1:1",
            )
        self.assertEqual(
            wallets.get_balance("userA").balance_microtokens, 995 * MICROTOKENS_PER_CT
        )
        self.assertEqual(len(storage.list_ledger_entries()), 2)

    def test_ledger_rejects_duplicate_key(self):
        storage = InMemoryStorage()
        wallets = WalletService(storage)
        wallets.create_wallet("userA")
        entry = storage.list_ledger_entries()[0]
        self.assertFalse(storage.append_ledger_entry(entry))

    def test_reconcile_detects_tampering(self):
        storage = InMemoryStorage()
        wallets = WalletService(storage)
        wallets.create_wallet("userA")
        wallet = storage.get_wallet_by_owner("userA")
        storage.update_wallet(
            wallet.wallet_id, wallet.balance_microtokens + 1, expected_version=wallet.version
        )
        report = wallets.reconcile("userA")
        self.assertFalse(report["ok"])
        self.assertEqual(report["difference_microtokens"], 1)


class EstimateTests(unittest.TestCase):
    def test_estimate_uses_frozen_policy(self):
        wallets = WalletService(InMemoryStorage())
        wallets.create_wallet("userA")
        estimate = wallets.estimate_cost(
            "vm",
            ResourceAllocation(cpu=Decimal(4), ram_mib=8192, disk_gib=80),
            "running",
            3 * 3600,
        )
        self.assertEqual(estimate["estimated_cost_ct"], "60")
        self.assertEqual(estimate["hourly_rate_ct"], "20")
        self.assertEqual(estimate["pricing_version"], "v1")

    def test_spending_summary_reports_charges_and_arrears(self):
        storage = InMemoryStorage()
        wallets = WalletService(storage)
        wallets.create_wallet("userA")
        wallets.deduct_credits(
            "userA",
            amount_microtokens=ct_to_micro("12.5"),
            actor=WORKER,
            reason="usage",
            idempotency_key="c1",
            resource_id="vm1",
            resource_type="vm",
            pricing_version="v1",
        )
        wallets.record_unpaid_charge(
            "userA",
            resource_id="vm1",
            resource_type="vm",
            interval_start=datetime(2026, 3, 1, tzinfo=timezone.utc),
            interval_end=datetime(2026, 3, 1, 1, tzinfo=timezone.utc),
            pricing_version="v1",
            arrears_microtokens=ct_to_micro("3"),
            idempotency_key="c2",
            reason="unpaid",
        )
        summary = wallets.spending_summary("userA")
        self.assertEqual(summary["charged_ct"], "12.5")
        self.assertEqual(summary["outstanding_arrears_ct"], "3")
        self.assertEqual(summary["charge_by_resource"], {"vm1": "12.5"})


class SQLiteParityTests(unittest.TestCase):
    def test_same_flow_on_sqlite(self):
        storage = SQLiteStorage(":memory:")
        wallets = WalletService(storage)
        wallets.create_wallet("userA")
        wallets.deduct_credits(
            "userA",
            amount_microtokens=ct_to_micro("60"),
            actor=WORKER,
            reason="usage",
            idempotency_key="charge:1",
        )
        self.assertEqual(wallets.get_balance("userA").balance_ct, Decimal("940"))
        self.assertTrue(wallets.reconcile("userA")["ok"])

    def test_transaction_rolls_back_charge(self):
        storage = SQLiteStorage(":memory:")
        wallets = WalletService(storage)
        wallets.create_wallet("userA")
        with self.assertRaises(RuntimeError):
            with storage.transaction():
                wallets.deduct_credits(
                    "userA",
                    amount_microtokens=ct_to_micro("100"),
                    actor=WORKER,
                    reason="usage",
                    idempotency_key="charge:rollback",
                )
                raise RuntimeError("crash before commit")
        self.assertEqual(wallets.get_balance("userA").balance_ct, Decimal("1000"))
        self.assertEqual(len(storage.list_ledger_entries()), 1)  # only the grant


if __name__ == "__main__":
    unittest.main()
