"""Periodic billing worker.

Every tick (about 60 seconds) the worker:

1. collects billable intervals from the usage tracker (closed segments plus the
   open segment up to *now*, so the charge reflects real elapsed time rather
   than an assumed fixed tick);
2. prices each interval with the frozen version that was effective for it;
3. writes the charge and advances the billing cursor inside one transaction, so
   a crash can never leave a charge without its cursor or vice versa;
4. uses an idempotency key derived from resource + interval + pricing version,
   so a replayed or duplicated tick cannot charge twice;
5. on a shortfall, charges what the wallet can cover, records the remainder as
   arrears on the ledger entry, notifies the owner, asks for a graceful stop and
   revokes sessions. It never deletes disks and never rounds a balance up to
   zero to hide an outstanding charge.

Admission: before a resource starts, ``admit`` reserves a minimum credit window.
Users cannot pass their own balance, duration, rate or owner id.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Callable, Dict, List, Optional, Protocol

from .pricing import (
    MICROTOKENS_PER_CT,
    SECONDS_PER_HOUR,
    PricingPolicyStore,
    ResourceAllocation,
    default_policy_store,
    utcnow,
)
from .storage_interface import StorageAdapter
from .usage_tracker import BillableInterval, UsageTracker
from .wallet import (
    WORKER,
    InsufficientCredit,
    WalletError,
    WalletFrozen,
    WalletService,
    ct_to_micro,
)

DEFAULT_TICK_SECONDS = 60
DEFAULT_LOW_BALANCE_CT = Decimal("50")
DEFAULT_MIN_RESERVATION_SECONDS = 3600


class Notifier(Protocol):
    def low_balance(self, owner_id: str, balance_microtokens: int, arrears_microtokens: int) -> None:
        ...

    def depleted(self, owner_id: str, arrears_microtokens: int) -> None:
        ...

    def stop_failed(self, owner_id: str, resource_id: str, detail: str) -> None:
        ...


class Stopper(Protocol):
    """Callback into the container/VM layer to request a graceful stop."""

    def request_stop(self, owner_id: str, resource_id: str) -> bool:
        ...

    def revoke_sessions(self, owner_id: str, resource_id: str) -> int:
        ...


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: List[Dict[str, object]] = []

    def low_balance(self, owner_id, balance_microtokens, arrears_microtokens) -> None:
        self.events.append(
            {
                "kind": "low_balance",
                "owner_id": owner_id,
                "balance_ct": str(Decimal(balance_microtokens) / MICROTOKENS_PER_CT),
                "arrears_ct": str(Decimal(arrears_microtokens) / MICROTOKENS_PER_CT),
            }
        )

    def depleted(self, owner_id, arrears_microtokens) -> None:
        self.events.append(
            {
                "kind": "depleted",
                "owner_id": owner_id,
                "arrears_ct": str(Decimal(arrears_microtokens) / MICROTOKENS_PER_CT),
            }
        )

    def stop_failed(self, owner_id, resource_id, detail) -> None:
        self.events.append(
            {
                "kind": "stop_failed",
                "owner_id": owner_id,
                "resource_id": resource_id,
                "detail": detail,
            }
        )


class RecordingStopper:
    def __init__(self, succeed: bool = True) -> None:
        self.succeed = succeed
        self.stopped: List[Dict[str, str]] = []
        self.revoked: List[Dict[str, str]] = []

    def request_stop(self, owner_id: str, resource_id: str) -> bool:
        self.stopped.append({"owner_id": owner_id, "resource_id": resource_id})
        return self.succeed

    def revoke_sessions(self, owner_id: str, resource_id: str) -> int:
        self.revoked.append({"owner_id": owner_id, "resource_id": resource_id})
        return 1


@dataclass
class TickReport:
    started_at: datetime
    finished_at: datetime
    intervals: int = 0
    charges: int = 0
    duplicates_skipped: int = 0
    charged_microtokens: int = 0
    arrears_microtokens: int = 0
    depleted_owners: List[str] = field(default_factory=list)
    low_balance_owners: List[str] = field(default_factory=list)
    errors: List[Dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, object]:
        return {
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "elapsed_seconds": (self.finished_at - self.started_at).total_seconds(),
            "intervals": self.intervals,
            "charges": self.charges,
            "duplicates_skipped": self.duplicates_skipped,
            "charged_ct": str(Decimal(self.charged_microtokens) / MICROTOKENS_PER_CT),
            "arrears_ct": str(Decimal(self.arrears_microtokens) / MICROTOKENS_PER_CT),
            "depleted_owners": list(self.depleted_owners),
            "low_balance_owners": list(self.low_balance_owners),
            "errors": list(self.errors),
        }


class BillingWorker:
    def __init__(
        self,
        storage: StorageAdapter,
        wallets: WalletService,
        tracker: UsageTracker,
        policies: Optional[PricingPolicyStore] = None,
        clock: Optional[Callable[[], datetime]] = None,
        notifier: Optional[Notifier] = None,
        stopper: Optional[Stopper] = None,
        tick_seconds: int = DEFAULT_TICK_SECONDS,
        low_balance_ct: Decimal = DEFAULT_LOW_BALANCE_CT,
        min_reservation_seconds: int = DEFAULT_MIN_RESERVATION_SECONDS,
    ) -> None:
        self.storage = storage
        self.wallets = wallets
        self.tracker = tracker
        self.policies = policies or wallets.policies
        self.clock = clock or utcnow
        self.notifier = notifier or RecordingNotifier()
        self.stopper = stopper
        self.tick_seconds = tick_seconds
        self.low_balance_micro = ct_to_micro(low_balance_ct)
        self.min_reservation_seconds = min_reservation_seconds
        self._depleted: Dict[str, int] = {}

    # -- admission --------------------------------------------------------
    def admit(
        self,
        owner_id: str,
        resource_type: str,
        allocation: ResourceAllocation,
        seconds: Optional[int] = None,
    ) -> Dict[str, object]:
        """Pre-flight credit check before a resource is created or started."""
        window = seconds or self.min_reservation_seconds
        estimate = self.wallets.estimate_cost(
            resource_type, allocation, "running", window
        )
        required = int(estimate["estimated_cost_microtokens"])
        try:
            balance = self.wallets.wallet_for(owner_id)
        except WalletError as exc:
            return {
                "admitted": False,
                "reason": "no_wallet",
                "message": str(exc),
                "required_microtokens": required,
            }
        if owner_id in self._depleted:
            return {
                "admitted": False,
                "reason": "account_depleted",
                "message": "balance exhausted; settle outstanding charges before starting new compute",
                "required_microtokens": required,
                "balance_microtokens": balance.balance_microtokens,
            }
        if balance.frozen:
            return {
                "admitted": False,
                "reason": "wallet_frozen",
                "message": "wallet is frozen",
                "required_microtokens": required,
                "balance_microtokens": balance.balance_microtokens,
            }
        if balance.balance_microtokens < required:
            return {
                "admitted": False,
                "reason": "insufficient_credit",
                "message": "insufficient Cloud Tokens for the minimum reservation window",
                "required_microtokens": required,
                "balance_microtokens": balance.balance_microtokens,
                "shortfall_microtokens": required - balance.balance_microtokens,
            }
        return {
            "admitted": True,
            "required_microtokens": required,
            "balance_microtokens": balance.balance_microtokens,
            "reservation_seconds": window,
            "hourly_rate_ct": estimate["hourly_rate_ct"],
            "pricing_version": estimate["pricing_version"],
        }

    # -- charging ---------------------------------------------------------
    def run_once(self, now: Optional[datetime] = None) -> TickReport:
        started = self.clock()
        moment = now or started
        report = TickReport(started_at=started, finished_at=started)
        intervals = self.tracker.collect_billable(moment)
        report.intervals = len(intervals)
        by_owner: Dict[str, List[BillableInterval]] = {}
        for interval in intervals:
            by_owner.setdefault(interval.owner_id, []).append(interval)

        for owner_id, owner_intervals in by_owner.items():
            self._bill_owner(owner_id, owner_intervals, moment, report)

        self.tracker.commit_billed(moment, {i.resource_id for i in intervals})
        report.finished_at = self.clock()
        return report

    def _bill_owner(
        self,
        owner_id: str,
        intervals: List[BillableInterval],
        now: datetime,
        report: TickReport,
    ) -> None:
        for interval in intervals:
            policy = self.policies.get(interval.pricing_version or self.policies.current(now).version)
            amount, new_carry = self._next_amount(interval, policy)
            key = self._charge_key(interval)
            if self.storage.find_entry_by_idempotency(key) is not None:
                report.duplicates_skipped += 1
                continue
            if amount == 0:
                continue
            wallet = self.wallets.wallet_for(owner_id)
            if wallet.balance_microtokens < amount:
                self._charge_with_shortfall(
                    owner_id, interval, amount, wallet.balance_microtokens, key, new_carry, report
                )
                continue
            try:
                with self.storage.transaction():
                    self.wallets.deduct_credits(
                        owner_id,
                        amount_microtokens=amount,
                        actor=WORKER,
                        reason=f"{interval.resource_type} usage {interval.state}",
                        idempotency_key=key,
                        resource_id=interval.resource_id,
                        interval_start=interval.start,
                        interval_end=interval.end,
                        pricing_version=policy.version,
                    )
                    self._save_carry(interval.resource_id, new_carry)
            except InsufficientCredit:
                # Lost a race with another writer: re-read and retry once.
                wallet = self.wallets.wallet_for(owner_id)
                self._charge_with_shortfall(
                    owner_id, interval, amount, wallet.balance_microtokens, key, new_carry, report
                )
                continue
            except WalletFrozen as exc:
                report.errors.append({"owner_id": owner_id, "error": str(exc)})
                continue
            report.charges += 1
            report.charged_microtokens += amount

        self._check_balance(owner_id, report)

    def _next_amount(self, interval: BillableInterval, policy) -> tuple:
        """Microtokens to charge now, carrying the sub-microtoken remainder.

        The exact amount is ``rate * seconds / 3600`` in microtokens, which is
        rarely a whole number (a 60-second tick of a 20 CT/h VM is 333333.333
        uCT). Rounding every short tick down would slowly under-charge, so the
        fraction is carried on the resource as an exact rational and added to
        the next tick. The total charged for a period therefore equals the
        rounded charge of the whole period, which is why 3 hours of a 4 vCPU /
        8 GiB / 80 GiB VM costs exactly 60 CT even when billed every minute.
        """
        exact = (
            Fraction(policy.hourly_rate_ct(
                interval.resource_type, interval.allocation, interval.state
            ))
            * interval.seconds
            / 3600
            * MICROTOKENS_PER_CT
        )
        carry = self._load_carry(interval.resource_id)
        total = exact + carry
        amount = total.numerator // total.denominator  # floor for non-negative
        return amount, total - amount

    def _load_carry(self, resource_id: str) -> Fraction:
        raw = self.storage.get_cursor(self._carry_key(resource_id)) or {}
        if raw.get("num") and raw.get("den"):
            return Fraction(int(raw["num"]), int(raw["den"]))  # type: ignore[arg-type]
        return Fraction(0)

    def _save_carry(self, resource_id: str, carry: Fraction) -> None:
        self.storage.set_cursor(
            self._carry_key(resource_id),
            {"num": str(carry.numerator), "den": str(carry.denominator)},
        )

    @staticmethod
    def _carry_key(resource_id: str) -> str:
        return f"carry:{resource_id}"

    def _charge_with_shortfall(
        self,
        owner_id: str,
        interval: BillableInterval,
        amount: int,
        available: int,
        key: str,
        new_carry: Fraction,
        report: TickReport,
    ) -> None:
        policy = self.policies.get(interval.pricing_version or self.policies.current().version)
        chargeable = max(0, min(available, amount))
        arrears = amount - chargeable
        with self.storage.transaction():
            if chargeable:
                self.wallets.deduct_credits(
                    owner_id,
                    amount_microtokens=chargeable,
                    actor=WORKER,
                    reason=(
                        f"{interval.resource_type} usage {interval.state} "
                        "(partial: balance exhausted)"
                    ),
                    idempotency_key=key,
                    resource_id=interval.resource_id,
                    interval_start=interval.start,
                    interval_end=interval.end,
                    pricing_version=policy.version,
                    arrears_microtokens=arrears,
                )
            else:
                self.wallets.record_unpaid_charge(
                    owner_id,
                    resource_id=interval.resource_id,
                    resource_type=interval.resource_type,
                    interval_start=interval.start,
                    interval_end=interval.end,
                    pricing_version=policy.version,
                    arrears_microtokens=arrears,
                    idempotency_key=key,
                    reason=f"{interval.resource_type} usage {interval.state} (unpaid)",
                )
            self._save_carry(interval.resource_id, new_carry)
        report.charges += 1 if chargeable else 0
        report.charged_microtokens += chargeable
        report.arrears_microtokens += arrears
        if owner_id not in report.depleted_owners:
            report.depleted_owners.append(owner_id)
        self._on_depleted(owner_id, interval, arrears, report)

    def _on_depleted(
        self, owner_id: str, interval: BillableInterval, arrears: int, report: TickReport
    ) -> None:
        self._depleted[owner_id] = self._depleted.get(owner_id, 0) + arrears
        self.notifier.depleted(owner_id, self._depleted[owner_id])
        if self.stopper is None:
            return
        # Graceful stop only: disks and files are never deleted by billing.
        stopped = self.stopper.request_stop(owner_id, interval.resource_id)
        revoked = self.stopper.revoke_sessions(owner_id, interval.resource_id)
        if not stopped:
            self.notifier.stop_failed(
                owner_id,
                interval.resource_id,
                "graceful stop was not confirmed; escalating per policy",
            )
            report.errors.append(
                {
                    "owner_id": owner_id,
                    "resource_id": interval.resource_id,
                    "error": "stop_failed",
                    "revoked_sessions": str(revoked),
                }
            )

    def _check_balance(self, owner_id: str, report: TickReport) -> None:
        try:
            wallet = self.wallets.wallet_for(owner_id)
        except WalletError:
            return
        if wallet.balance_microtokens < self.low_balance_micro:
            self.notifier.low_balance(owner_id, wallet.balance_microtokens, 0)
            report.low_balance_owners.append(owner_id)

    # -- housekeeping -----------------------------------------------------
    @staticmethod
    def _charge_key(interval: BillableInterval) -> str:
        return (
            f"charge:{interval.resource_id}:{interval.start.isoformat()}:"
            f"{interval.end.isoformat()}:{interval.pricing_version}"
        )

    def arrears_for(self, owner_id: str) -> int:
        return self._depleted.get(owner_id, 0)

    def clear_depletion(self, owner_id: str) -> None:
        """Called once the owner settles outstanding charges."""
        self._depleted.pop(owner_id, None)

    def run_for(self, ticks: int, seconds_between: int = 0, sleep: bool = False) -> List[TickReport]:
        """Run a bounded number of ticks (demo/test helper)."""
        reports = []
        for _ in range(ticks):
            reports.append(self.run_once())
            if sleep and seconds_between:
                time.sleep(seconds_between)
        return reports

    def reconcile(self) -> List[Dict[str, object]]:
        """Wallet-vs-ledger reconciliation for every wallet (read-only)."""
        out = []
        for raw in self.storage.list_usage_states():
            owner_id = str(raw.get("owner_id"))
            try:
                out.append(self.wallets.reconcile(owner_id))
            except WalletError:
                continue
        return out
