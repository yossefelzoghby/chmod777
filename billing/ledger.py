"""Immutable wallet ledger.

Invariants enforced here (and asserted by the tests):

1. Append-only. Entries are never updated or deleted; there is no API to do it.
2. Every entry carries a unique ``idempotency_key``; a replayed charge, credit
   or refund is rejected instead of applied twice.
3. ``balance_after_microtokens`` of each entry equals the previous balance plus
   the signed amount, so replaying the ledger reproduces the wallet balance.
4. ``reconcile()`` compares the wallet balance with the ledger sum and reports a
   discrepancy instead of silently repairing history.
5. Signed amounts: credits are positive, charges negative. Balances never go
   negative; arrears (unpaid storage/compute after depletion) are recorded as a
   separate positive ``arrears`` amount on the charge entry rather than by
   hiding a negative balance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Dict, Iterable, List, Optional

from .pricing import MICROTOKENS_PER_CT, utcnow


class EntryType(str, Enum):
    GRANT = "grant"
    CHARGE = "charge"
    REFUND = "refund"
    ADJUSTMENT = "adjustment"


class LedgerError(Exception):
    """Raised when a ledger invariant would be violated."""


@dataclass(frozen=True)
class LedgerEntry:
    entry_id: str
    wallet_id: str
    owner_id: str
    entry_type: EntryType
    amount_microtokens: int  # signed
    balance_after_microtokens: int
    idempotency_key: str
    created_at: datetime
    resource_id: Optional[str] = None
    resource_type: Optional[str] = None
    interval_start: Optional[datetime] = None
    interval_end: Optional[datetime] = None
    pricing_version: Optional[str] = None
    actor: str = "system"
    reason: str = ""
    arrears_microtokens: int = 0
    metadata: Dict[str, str] = field(default_factory=dict)

    @property
    def amount_ct(self) -> float:
        return self.amount_microtokens / MICROTOKENS_PER_CT

    def as_dict(self) -> Dict[str, object]:
        return {
            "entry_id": self.entry_id,
            "wallet_id": self.wallet_id,
            "owner_id": self.owner_id,
            "entry_type": self.entry_type.value,
            "amount_microtokens": self.amount_microtokens,
            "balance_after_microtokens": self.balance_after_microtokens,
            "idempotency_key": self.idempotency_key,
            "created_at": self.created_at.isoformat(),
            "resource_id": self.resource_id,
            "resource_type": self.resource_type,
            "interval_start": self.interval_start.isoformat() if self.interval_start else None,
            "interval_end": self.interval_end.isoformat() if self.interval_end else None,
            "pricing_version": self.pricing_version,
            "actor": self.actor,
            "reason": self.reason,
            "arrears_microtokens": self.arrears_microtokens,
            "metadata": dict(self.metadata),
        }


class Ledger:
    """In-memory append-only ledger with invariant checks.

    Persistence lives in :mod:`storage_interface`; the SQLite adapter stores the
    same fields and enforces the same unique key, so the invariants survive a
    process restart.
    """

    def __init__(self) -> None:
        self._entries: List[LedgerEntry] = []
        self._by_key: Dict[str, LedgerEntry] = {}
        self._by_id: Dict[str, LedgerEntry] = {}

    def append(self, entry: LedgerEntry) -> LedgerEntry:
        if entry.idempotency_key in self._by_key:
            raise LedgerError(
                f"duplicate idempotency key {entry.idempotency_key!r}"
            )
        if entry.entry_id in self._by_id:
            raise LedgerError(f"duplicate entry id {entry.entry_id!r}")
        if entry.entry_type in (EntryType.GRANT, EntryType.REFUND, EntryType.ADJUSTMENT):
            if entry.amount_microtokens < 0 and entry.entry_type == EntryType.GRANT:
                raise LedgerError("a grant cannot be negative")
        if entry.balance_after_microtokens < 0:
            raise LedgerError("ledger entries may not record a negative balance")
        self._entries.append(entry)
        self._by_key[entry.idempotency_key] = entry
        self._by_id[entry.entry_id] = entry
        return entry

    def entries(self, wallet_id: Optional[str] = None) -> List[LedgerEntry]:
        if wallet_id is None:
            return list(self._entries)
        return [e for e in self._entries if e.wallet_id == wallet_id]

    def get(self, entry_id: str) -> Optional[LedgerEntry]:
        return self._by_id.get(entry_id)

    def find_by_idempotency(self, key: str) -> Optional[LedgerEntry]:
        return self._by_key.get(key)

    def balance_from_entries(self, wallet_id: str) -> int:
        return sum(e.amount_microtokens for e in self.entries(wallet_id))

    def reconcile(self, wallet_id: str, wallet_balance_microtokens: int) -> Dict[str, object]:
        """Compare the stored balance with the ledger sum (read-only)."""
        derived = self.balance_from_entries(wallet_id)
        ok = derived == wallet_balance_microtokens
        return {
            "ok": ok,
            "wallet_id": wallet_id,
            "wallet_balance_microtokens": wallet_balance_microtokens,
            "ledger_balance_microtokens": derived,
            "difference_microtokens": wallet_balance_microtokens - derived,
            "entry_count": len(self.entries(wallet_id)),
        }

    def assert_consistent(self, wallet_id: str) -> None:
        running = 0
        for entry in self.entries(wallet_id):
            running += entry.amount_microtokens
            if running != entry.balance_after_microtokens:
                raise LedgerError(
                    f"entry {entry.entry_id} records balance "
                    f"{entry.balance_after_microtokens} but replay gives {running}"
                )
            if running < 0:
                raise LedgerError(f"negative running balance at entry {entry.entry_id}")


def make_entry(
    *,
    entry_id: str,
    wallet_id: str,
    owner_id: str,
    entry_type: EntryType,
    amount_microtokens: int,
    balance_after_microtokens: int,
    idempotency_key: str,
    created_at: Optional[datetime] = None,
    **kwargs: object,
) -> LedgerEntry:
    return LedgerEntry(
        entry_id=entry_id,
        wallet_id=wallet_id,
        owner_id=owner_id,
        entry_type=entry_type,
        amount_microtokens=amount_microtokens,
        balance_after_microtokens=balance_after_microtokens,
        idempotency_key=idempotency_key,
        created_at=created_at or utcnow(),
        **kwargs,  # type: ignore[arg-type]
    )


def total_by_type(entries: Iterable[LedgerEntry]) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for entry in entries:
        totals[entry.entry_type.value] = (
            totals.get(entry.entry_type.value, 0) + entry.amount_microtokens
        )
    return totals
