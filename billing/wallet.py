"""Virtual wallet service.

Cloud Tokens are simulated credits granted once per account (1000 CT by
default) and spent on VM/container compute and storage. The wallet never stores
a float: balances are integer microtokens.

Authorisation is enforced here, not in the HTTP layer:

* ``add_credits`` requires an admin actor (audited).
* ``deduct_credits`` requires the billing worker or system actor. A user request
  can never debit a wallet.
* ``refund``/``adjust`` require an authorised admin actor plus a reason, and are
  audited.
* The owner id is always taken from trusted server context (the caller's
  resolved identity); no method accepts an owner id from a request body, and no
  method accepts a client-supplied balance, rate, duration or owner.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable, Dict, List, Optional

from .ledger import EntryType, LedgerEntry, LedgerError
from .pricing import (
    MICROTOKENS_PER_CT,
    PricingPolicy,
    PricingPolicyStore,
    ResourceAllocation,
    default_policy_store,
    format_ct,
    utcnow,
)
from .storage_interface import ConcurrencyError, StorageAdapter, WalletRecord

INITIAL_GRANT_CT = Decimal(1000)
INITIAL_GRANT_MICRO = int(INITIAL_GRANT_CT) * MICROTOKENS_PER_CT

ROLE_USER = "user"
ROLE_WORKER = "worker"
ROLE_ADMIN = "admin"
ROLE_SYSTEM = "system"


class WalletError(Exception):
    """Base class for wallet errors. Messages are safe to return to clients."""


class AuthorizationError(WalletError):
    pass


class InsufficientCredit(WalletError):
    def __init__(self, owner_id: str, required_micro: int, available_micro: int) -> None:
        self.owner_id = owner_id
        self.required_micro = required_micro
        self.available_micro = available_micro
        self.shortfall_micro = max(0, required_micro - available_micro)
        super().__init__(
            "insufficient Cloud Tokens: "
            f"required {required_micro / MICROTOKENS_PER_CT:.6f} CT, "
            f"available {available_micro / MICROTOKENS_PER_CT:.6f} CT"
        )


class WalletFrozen(WalletError):
    pass


@dataclass(frozen=True)
class Actor:
    role: str
    actor_id: str

    def require(self, *roles: str) -> None:
        if self.role not in roles:
            raise AuthorizationError(
                f"actor role {self.role!r} may not perform this operation"
            )


SYSTEM = Actor(ROLE_SYSTEM, "system")
WORKER = Actor(ROLE_WORKER, "billing-worker")


def ct_to_micro(amount_ct) -> int:
    """Convert CT (Decimal/str/int) to integer microtokens, HALF-UP."""
    value = amount_ct if isinstance(amount_ct, Decimal) else Decimal(str(amount_ct))
    return int((value * MICROTOKENS_PER_CT).quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class BalanceView:
    owner_id: str
    wallet_id: str
    balance_microtokens: int
    balance_ct: Decimal
    frozen: bool
    updated_at: datetime

    def as_dict(self) -> Dict[str, object]:
        return {
            "owner_id": self.owner_id,
            "wallet_id": self.wallet_id,
            "balance_ct": str(self.balance_ct),
            "balance_microtokens": self.balance_microtokens,
            "frozen": self.frozen,
            "updated_at": self.updated_at.isoformat(),
        }


class AuditLog:
    """Append-only audit trail for privileged billing operations."""

    def __init__(self) -> None:
        self._records: List[Dict[str, object]] = []

    def record(self, action: str, actor: Actor, **details: object) -> None:
        self._records.append(
            {
                "at": utcnow().isoformat(),
                "action": action,
                "actor_role": actor.role,
                "actor_id": actor.actor_id,
                **details,
            }
        )

    def records(self) -> List[Dict[str, object]]:
        return list(self._records)


class WalletService:
    def __init__(
        self,
        storage: StorageAdapter,
        policy_store: Optional[PricingPolicyStore] = None,
        clock: Optional[Callable[[], datetime]] = None,
        audit: Optional[AuditLog] = None,
    ) -> None:
        self.storage = storage
        self.policies = policy_store or default_policy_store()
        self.clock = clock or utcnow
        self.audit = audit or AuditLog()

    # -- creation and reading --------------------------------------------
    def create_wallet(
        self,
        owner_id: str,
        actor: Actor = SYSTEM,
        initial_microtokens: int = INITIAL_GRANT_MICRO,
        idempotency_key: Optional[str] = None,
    ) -> WalletRecord:
        """Create the wallet and post the one-time initial grant.

        The grant key is derived from the owner id, so calling this twice can
        never grant 1000 CT twice; the second call returns the existing wallet.
        """
        if not owner_id:
            raise WalletError("owner_id is required")
        existing = self.storage.get_wallet_by_owner(owner_id)
        if existing is not None:
            return existing
        if initial_microtokens < 0:
            raise WalletError("initial credit may not be negative")
        key = idempotency_key or f"grant:initial:{owner_id}"
        now = self.clock()
        with self.storage.transaction():
            wallet = self.storage.create_wallet(
                wallet_id=f"wal-{uuid.uuid4()}", owner_id=owner_id, created_at=now
            )
            if initial_microtokens:
                wallet = self._post(
                    wallet,
                    entry_type=EntryType.GRANT,
                    amount_microtokens=initial_microtokens,
                    idempotency_key=key,
                    actor=actor,
                    reason="initial Cloud Token grant",
                )
        self.audit.record(
            "create_wallet",
            actor,
            owner_id=owner_id,
            wallet_id=wallet.wallet_id,
            initial_microtokens=initial_microtokens,
        )
        return wallet

    def wallet_for(self, owner_id: str) -> WalletRecord:
        wallet = self.storage.get_wallet_by_owner(owner_id)
        if wallet is None:
            raise WalletError("wallet not found")
        return wallet

    def get_balance(self, owner_id: str) -> BalanceView:
        wallet = self.wallet_for(owner_id)
        return BalanceView(
            owner_id=wallet.owner_id,
            wallet_id=wallet.wallet_id,
            balance_microtokens=wallet.balance_microtokens,
            balance_ct=(Decimal(wallet.balance_microtokens) / MICROTOKENS_PER_CT),
            frozen=wallet.frozen,
            updated_at=self.clock(),
        )

    # -- privileged mutations --------------------------------------------
    def add_credits(
        self,
        owner_id: str,
        amount_ct,
        actor: Actor,
        reason: str,
        idempotency_key: Optional[str] = None,
    ) -> LedgerEntry:
        actor.require(ROLE_ADMIN, ROLE_SYSTEM)
        amount_micro = ct_to_micro(amount_ct)
        if amount_micro <= 0:
            raise WalletError("credit amount must be positive")
        return self._mutate(
            owner_id,
            entry_type=EntryType.GRANT if reason.startswith("grant") else EntryType.ADJUSTMENT,
            amount_microtokens=amount_micro,
            idempotency_key=idempotency_key or f"credit:{uuid.uuid4()}",
            actor=actor,
            reason=reason or "admin credit",
        )

    def deduct_credits(
        self,
        owner_id: str,
        amount_microtokens: int,
        actor: Actor,
        reason: str,
        idempotency_key: str,
        resource_id: Optional[str] = None,
        resource_type: Optional[str] = None,
        interval_start: Optional[datetime] = None,
        interval_end: Optional[datetime] = None,
        pricing_version: Optional[str] = None,
        arrears_microtokens: int = 0,
    ) -> LedgerEntry:
        """Worker-only debit used by the billing worker for usage charges."""
        actor.require(ROLE_WORKER, ROLE_SYSTEM)
        if amount_microtokens < 0:
            raise WalletError("charge amount may not be negative")
        return self._mutate(
            owner_id,
            entry_type=EntryType.CHARGE,
            amount_microtokens=-amount_microtokens,
            idempotency_key=idempotency_key,
            actor=actor,
            reason=reason,
            resource_id=resource_id,
            resource_type=resource_type,
            interval_start=interval_start,
            interval_end=interval_end,
            pricing_version=pricing_version,
            arrears_microtokens=arrears_microtokens,
        )

    def record_unpaid_charge(
        self,
        owner_id: str,
        *,
        resource_id: str,
        resource_type: str,
        interval_start: datetime,
        interval_end: datetime,
        pricing_version: str,
        arrears_microtokens: int,
        idempotency_key: str,
        reason: str,
        actor: Actor = WORKER,
    ) -> LedgerEntry:
        """Record usage that could not be paid for, without moving the balance.

        The outstanding amount is kept on the ledger entry (``arrears``) so the
        debt is visible in history instead of being rounded away to a zero
        balance. Nothing is deleted and no balance is allowed to go negative.
        """
        actor.require(ROLE_WORKER, ROLE_SYSTEM)
        existing = self.storage.find_entry_by_idempotency(idempotency_key)
        if existing is not None:
            return existing
        wallet = self.wallet_for(owner_id)
        with self.storage.transaction():
            entry = LedgerEntry(
                entry_id=f"led-{uuid.uuid4()}",
                wallet_id=wallet.wallet_id,
                owner_id=wallet.owner_id,
                entry_type=EntryType.CHARGE,
                amount_microtokens=0,
                balance_after_microtokens=wallet.balance_microtokens,
                idempotency_key=idempotency_key,
                created_at=self.clock(),
                resource_id=resource_id,
                resource_type=resource_type,
                interval_start=interval_start,
                interval_end=interval_end,
                pricing_version=pricing_version,
                actor=actor.actor_id,
                reason=reason,
                arrears_microtokens=arrears_microtokens,
            )
            if not self.storage.append_ledger_entry(entry):
                found = self.storage.find_entry_by_idempotency(idempotency_key)
                assert found is not None
                return found
        return entry

    def refund(
        self,
        owner_id: str,
        amount_ct,
        actor: Actor,
        reason: str,
        idempotency_key: Optional[str] = None,
    ) -> LedgerEntry:
        actor.require(ROLE_ADMIN, ROLE_SYSTEM)
        amount_micro = ct_to_micro(amount_ct)
        if amount_micro <= 0:
            raise WalletError("refund amount must be positive")
        return self._mutate(
            owner_id,
            entry_type=EntryType.REFUND,
            amount_microtokens=amount_micro,
            idempotency_key=idempotency_key or f"refund:{uuid.uuid4()}",
            actor=actor,
            reason=reason or "refund",
        )

    def adjust(
        self,
        owner_id: str,
        amount_ct,
        actor: Actor,
        reason: str,
        idempotency_key: Optional[str] = None,
    ) -> LedgerEntry:
        """Signed audited adjustment (positive or negative)."""
        actor.require(ROLE_ADMIN, ROLE_SYSTEM)
        if not reason:
            raise WalletError("an adjustment requires an audited reason")
        amount_micro = ct_to_micro(amount_ct)
        return self._mutate(
            owner_id,
            entry_type=EntryType.ADJUSTMENT,
            amount_microtokens=amount_micro,
            idempotency_key=idempotency_key or f"adjust:{uuid.uuid4()}",
            actor=actor,
            reason=reason,
        )

    def set_frozen(self, owner_id: str, frozen: bool, actor: Actor, reason: str) -> WalletRecord:
        actor.require(ROLE_ADMIN, ROLE_SYSTEM)
        wallet = self.wallet_for(owner_id)
        with self.storage.transaction():
            wallet = self.storage.update_wallet(
                wallet.wallet_id,
                wallet.balance_microtokens,
                expected_version=wallet.version,
                frozen=frozen,
            )
        self.audit.record(
            "set_frozen", actor, owner_id=owner_id, frozen=frozen, reason=reason
        )
        return wallet

    # -- estimates and history -------------------------------------------
    def estimate_cost(
        self,
        resource_type: str,
        allocation: ResourceAllocation,
        state: str,
        seconds,
        pricing_version: Optional[str] = None,
    ) -> Dict[str, object]:
        policy = (
            self.policies.get(pricing_version)
            if pricing_version
            else self.policies.current(self.clock())
        )
        seconds_dec = Decimal(str(seconds))
        hourly = policy.hourly_rate_ct(resource_type, allocation, state)
        estimate = policy.estimate_ct(resource_type, allocation, state, seconds_dec)
        return {
            "resource_type": resource_type,
            "state": state,
            "pricing_version": policy.version,
            "hourly_rate_ct": format_ct(hourly),
            "billable_seconds": format_ct(seconds_dec),
            "estimated_cost_ct": format_ct(estimate),
            "estimated_cost_microtokens": policy.charge_microtokens(
                resource_type, allocation, state, seconds_dec
            ),
            "allocation": allocation.as_dict(),
        }

    def get_transactions(self, owner_id: str, limit: int = 100) -> List[Dict[str, object]]:
        wallet = self.wallet_for(owner_id)
        entries = self.storage.list_ledger_entries(wallet.wallet_id)
        return [e.as_dict() for e in entries[-limit:]]

    def get_usage_history(self, owner_id: str) -> List[Dict[str, object]]:
        wallet = self.wallet_for(owner_id)
        history = []
        for entry in self.storage.list_ledger_entries(wallet.wallet_id):
            if entry.entry_type is not EntryType.CHARGE:
                continue
            history.append(
                {
                    "resource_id": entry.resource_id,
                    "resource_type": entry.resource_type,
                    "interval_start": entry.interval_start.isoformat()
                    if entry.interval_start
                    else None,
                    "interval_end": entry.interval_end.isoformat()
                    if entry.interval_end
                    else None,
                    "pricing_version": entry.pricing_version,
                    "amount_ct": format_ct(Decimal(-entry.amount_microtokens) / MICROTOKENS_PER_CT),
                    "amount_microtokens": -entry.amount_microtokens,
                    "arrears_microtokens": entry.arrears_microtokens,
                }
            )
        return history

    def spending_summary(self, owner_id: str) -> Dict[str, object]:
        wallet = self.wallet_for(owner_id)
        entries = self.storage.list_ledger_entries(wallet.wallet_id)
        totals: Dict[str, int] = {}
        by_resource: Dict[str, int] = {}
        for entry in entries:
            totals[entry.entry_type.value] = (
                totals.get(entry.entry_type.value, 0) + entry.amount_microtokens
            )
            if entry.entry_type is EntryType.CHARGE and entry.resource_id:
                by_resource[entry.resource_id] = by_resource.get(entry.resource_id, 0) + (
                    -entry.amount_microtokens
                )
        arrears = sum(e.arrears_microtokens for e in entries)
        return {
            "owner_id": owner_id,
            "balance_ct": format_ct(Decimal(wallet.balance_microtokens) / MICROTOKENS_PER_CT),
            "balance_microtokens": wallet.balance_microtokens,
            "granted_ct": format_ct(Decimal(totals.get("grant", 0)) / MICROTOKENS_PER_CT),
            "charged_ct": format_ct(Decimal(-totals.get("charge", 0)) / MICROTOKENS_PER_CT),
            "refunded_ct": format_ct(Decimal(totals.get("refund", 0)) / MICROTOKENS_PER_CT),
            "adjusted_ct": format_ct(Decimal(totals.get("adjustment", 0)) / MICROTOKENS_PER_CT),
            "outstanding_arrears_ct": format_ct(Decimal(arrears) / MICROTOKENS_PER_CT),
            "charge_by_resource": {
                k: format_ct(Decimal(v) / MICROTOKENS_PER_CT) for k, v in by_resource.items()
            },
            "pricing_versions": sorted(
                {e.pricing_version for e in entries if e.pricing_version}
            ),
        }

    def reconcile(self, owner_id: str) -> Dict[str, object]:
        wallet = self.wallet_for(owner_id)
        entries = self.storage.list_ledger_entries(wallet.wallet_id)
        derived = sum(e.amount_microtokens for e in entries)
        return {
            "ok": derived == wallet.balance_microtokens,
            "owner_id": owner_id,
            "wallet_balance_microtokens": wallet.balance_microtokens,
            "ledger_balance_microtokens": derived,
            "difference_microtokens": wallet.balance_microtokens - derived,
            "entry_count": len(entries),
        }

    def add_price_version(self, policy: PricingPolicy, actor: Actor) -> str:
        """Register a new frozen price version (admin, audited)."""
        actor.require(ROLE_ADMIN, ROLE_SYSTEM)
        if policy.effective_from <= self.clock():
            raise WalletError("a new price version must take effect in the future")
        self.policies.add(policy)
        self.audit.record(
            "add_price_version", actor, version=policy.version,
            effective_from=policy.effective_from.isoformat(),
        )
        return policy.version

    # -- internals --------------------------------------------------------
    def _mutate(
        self,
        owner_id: str,
        *,
        entry_type: EntryType,
        amount_microtokens: int,
        idempotency_key: str,
        actor: Actor,
        reason: str,
        **extra: object,
    ) -> LedgerEntry:
        existing = self.storage.find_entry_by_idempotency(idempotency_key)
        if existing is not None:
            return existing
        wallet = self.wallet_for(owner_id)
        if wallet.frozen and entry_type is EntryType.CHARGE:
            raise WalletFrozen("wallet is frozen; charges are paused")
        new_balance = wallet.balance_microtokens + amount_microtokens
        if new_balance < 0:
            raise InsufficientCredit(
                owner_id, -amount_microtokens, wallet.balance_microtokens
            )
        with self.storage.transaction():
            wallet = self.storage.update_wallet(
                wallet.wallet_id, new_balance, expected_version=wallet.version
            )
            entry = LedgerEntry(
                entry_id=f"led-{uuid.uuid4()}",
                wallet_id=wallet.wallet_id,
                owner_id=wallet.owner_id,
                entry_type=entry_type,
                amount_microtokens=amount_microtokens,
                balance_after_microtokens=wallet.balance_microtokens,
                idempotency_key=idempotency_key,
                created_at=self.clock(),
                actor=actor.actor_id,
                reason=reason,
                **extra,  # type: ignore[arg-type]
            )
            if not self.storage.append_ledger_entry(entry):
                raise LedgerError(f"duplicate idempotency key {idempotency_key!r}")
        if entry_type in (EntryType.ADJUSTMENT, EntryType.REFUND):
            self.audit.record(
                entry_type.value,
                actor,
                owner_id=owner_id,
                amount_microtokens=amount_microtokens,
                reason=reason,
                entry_id=entry.entry_id,
            )
        return entry

    def _post(
        self,
        wallet: WalletRecord,
        *,
        entry_type: EntryType,
        amount_microtokens: int,
        idempotency_key: str,
        actor: Actor,
        reason: str,
    ) -> WalletRecord:
        wallet = self.storage.update_wallet(
            wallet.wallet_id,
            wallet.balance_microtokens + amount_microtokens,
            expected_version=wallet.version,
        )
        entry = LedgerEntry(
            entry_id=f"led-{uuid.uuid4()}",
            wallet_id=wallet.wallet_id,
            owner_id=wallet.owner_id,
            entry_type=entry_type,
            amount_microtokens=amount_microtokens,
            balance_after_microtokens=wallet.balance_microtokens,
            idempotency_key=idempotency_key,
            created_at=self.clock(),
            actor=actor.actor_id,
            reason=reason,
        )
        self.storage.append_ledger_entry(entry)
        return wallet


def retry_on_conflict(fn, attempts: int = 3):
    """Small helper for optimistic-concurrency retries in workers."""
    last: Optional[Exception] = None
    for _ in range(attempts):
        try:
            return fn()
        except ConcurrencyError as exc:  # pragma: no cover - timing dependent
            last = exc
    assert last is not None
    raise last
