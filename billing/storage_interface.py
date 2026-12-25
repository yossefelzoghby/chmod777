"""Storage adapter contract for the billing engine.

The billing engine never talks to a database directly: it goes through a small
adapter so the same code runs on the in-memory test store, SQLite for the
standalone demo, and (later, Member 5's work) PostgreSQL for the platform.

Required guarantees for every implementation:

* ``transaction()`` is atomic: either all writes inside the block commit or none
  do. Wallet balance updates and their ledger entries must be committed inside
  one transaction so a crash can never leave a charge without its ledger entry.
* ``append_ledger_entry`` is idempotent on ``idempotency_key``.
* ``record_event`` is idempotent on ``event_id`` (replayed usage events are
  dropped, not counted twice).
* Wallet updates are compare-and-set on ``version``; a concurrent writer that
  lost the race gets :class:`ConcurrencyError` and must retry. The SQLite
  adapter takes a write lock (``BEGIN IMMEDIATE``) so two worker processes
  serialise; PostgreSQL will use ``SELECT ... FOR UPDATE``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Protocol, runtime_checkable

from .ledger import EntryType, LedgerEntry


class StorageError(Exception):
    pass


class ConcurrencyError(StorageError):
    """Optimistic-concurrency conflict; the caller should retry the transaction."""


@dataclass
class WalletRecord:
    wallet_id: str
    owner_id: str
    balance_microtokens: int
    version: int
    frozen: bool
    created_at: datetime

    def as_dict(self) -> Dict[str, object]:
        return {
            "wallet_id": self.wallet_id,
            "owner_id": self.owner_id,
            "balance_microtokens": self.balance_microtokens,
            "version": self.version,
            "frozen": self.frozen,
            "created_at": self.created_at.isoformat(),
        }


@runtime_checkable
class StorageAdapter(Protocol):
    def transaction(self):  # pragma: no cover - protocol
        ...

    def create_wallet(self, wallet_id: str, owner_id: str, created_at: datetime) -> WalletRecord:
        ...

    def get_wallet(self, wallet_id: str) -> Optional[WalletRecord]:
        ...

    def get_wallet_by_owner(self, owner_id: str) -> Optional[WalletRecord]:
        ...

    def update_wallet(
        self,
        wallet_id: str,
        balance_microtokens: int,
        expected_version: int,
        frozen: Optional[bool] = None,
    ) -> WalletRecord:
        ...

    def append_ledger_entry(self, entry: LedgerEntry) -> bool:
        ...

    def list_ledger_entries(self, wallet_id: Optional[str] = None) -> List[LedgerEntry]:
        ...

    def find_entry_by_idempotency(self, key: str) -> Optional[LedgerEntry]:
        ...

    def record_event(self, event_id: str, payload: Dict[str, object]) -> bool:
        ...

    def list_events(self, resource_id: Optional[str] = None) -> List[Dict[str, object]]:
        ...

    def set_cursor(self, key: str, value: Dict[str, object]) -> None:
        ...

    def get_cursor(self, key: str) -> Optional[Dict[str, object]]:
        ...

    def save_usage_state(self, resource_id: str, state: Dict[str, object]) -> None:
        ...

    def load_usage_state(self, resource_id: str) -> Optional[Dict[str, object]]:
        ...

    def list_usage_states(self) -> List[Dict[str, object]]:
        ...


def _entry_to_row(entry: LedgerEntry) -> tuple:
    return (
        entry.entry_id,
        entry.wallet_id,
        entry.owner_id,
        entry.entry_type.value,
        entry.amount_microtokens,
        entry.balance_after_microtokens,
        entry.idempotency_key,
        entry.created_at.isoformat(),
        entry.resource_id,
        entry.resource_type,
        entry.interval_start.isoformat() if entry.interval_start else None,
        entry.interval_end.isoformat() if entry.interval_end else None,
        entry.pricing_version,
        entry.actor,
        entry.reason,
        entry.arrears_microtokens,
        json.dumps(entry.metadata, sort_keys=True),
    )


def _row_to_entry(row: tuple) -> LedgerEntry:
    return LedgerEntry(
        entry_id=row[0],
        wallet_id=row[1],
        owner_id=row[2],
        entry_type=EntryType(row[3]),
        amount_microtokens=row[4],
        balance_after_microtokens=row[5],
        idempotency_key=row[6],
        created_at=datetime.fromisoformat(row[7]),
        resource_id=row[8],
        resource_type=row[9],
        interval_start=datetime.fromisoformat(row[10]) if row[10] else None,
        interval_end=datetime.fromisoformat(row[11]) if row[11] else None,
        pricing_version=row[12],
        actor=row[13],
        reason=row[14],
        arrears_microtokens=row[15],
        metadata=json.loads(row[16] or "{}"),
    )


class InMemoryStorage:
    """Test/demo adapter. Single process, guarded by a re-entrant lock."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._wallets: Dict[str, WalletRecord] = {}
        self._owners: Dict[str, str] = {}
        self._entries: List[LedgerEntry] = []
        self._keys: Dict[str, LedgerEntry] = {}
        self._events: Dict[str, Dict[str, object]] = {}
        self._cursors: Dict[str, Dict[str, object]] = {}
        self._usage: Dict[str, Dict[str, object]] = {}
        self._snapshot: Optional[dict] = None

    # -- transactions -----------------------------------------------------
    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._snapshot is not None:
                # Nested transaction: join the outer one.
                yield
                return
            self._snapshot = self._dump()
            try:
                yield
            except BaseException:
                self._restore(self._snapshot)
                self._snapshot = None
                raise
            else:
                self._snapshot = None

    def _dump(self) -> dict:
        return {
            "wallets": {k: WalletRecord(**vars(v)) for k, v in self._wallets.items()},
            "owners": dict(self._owners),
            "entries": list(self._entries),
            "keys": dict(self._keys),
            "events": {k: dict(v) for k, v in self._events.items()},
            "cursors": {k: dict(v) for k, v in self._cursors.items()},
            "usage": {k: json.loads(json.dumps(v)) for k, v in self._usage.items()},
        }

    def _restore(self, snap: dict) -> None:
        self._wallets = snap["wallets"]
        self._owners = snap["owners"]
        self._entries = snap["entries"]
        self._keys = snap["keys"]
        self._events = snap["events"]
        self._cursors = snap["cursors"]
        self._usage = snap["usage"]

    # -- wallets ----------------------------------------------------------
    def create_wallet(self, wallet_id: str, owner_id: str, created_at: datetime) -> WalletRecord:
        with self._lock:
            if wallet_id in self._wallets:
                raise StorageError(f"wallet {wallet_id} already exists")
            if owner_id in self._owners:
                raise StorageError(f"owner {owner_id} already has a wallet")
            record = WalletRecord(
                wallet_id=wallet_id,
                owner_id=owner_id,
                balance_microtokens=0,
                version=0,
                frozen=False,
                created_at=created_at,
            )
            self._wallets[wallet_id] = record
            self._owners[owner_id] = wallet_id
            return WalletRecord(**vars(record))

    def get_wallet(self, wallet_id: str) -> Optional[WalletRecord]:
        with self._lock:
            rec = self._wallets.get(wallet_id)
            return WalletRecord(**vars(rec)) if rec else None

    def get_wallet_by_owner(self, owner_id: str) -> Optional[WalletRecord]:
        with self._lock:
            wallet_id = self._owners.get(owner_id)
            return self.get_wallet(wallet_id) if wallet_id else None

    def update_wallet(
        self,
        wallet_id: str,
        balance_microtokens: int,
        expected_version: int,
        frozen: Optional[bool] = None,
    ) -> WalletRecord:
        with self._lock:
            rec = self._wallets.get(wallet_id)
            if rec is None:
                raise StorageError(f"wallet {wallet_id} not found")
            if rec.version != expected_version:
                raise ConcurrencyError(
                    f"wallet {wallet_id} version {rec.version} != expected {expected_version}"
                )
            if balance_microtokens < 0:
                raise StorageError("wallet balance may not go negative")
            rec.balance_microtokens = balance_microtokens
            rec.version += 1
            if frozen is not None:
                rec.frozen = frozen
            return WalletRecord(**vars(rec))

    # -- ledger -----------------------------------------------------------
    def append_ledger_entry(self, entry: LedgerEntry) -> bool:
        with self._lock:
            if entry.idempotency_key in self._keys:
                return False
            self._entries.append(entry)
            self._keys[entry.idempotency_key] = entry
            return True

    def list_ledger_entries(self, wallet_id: Optional[str] = None) -> List[LedgerEntry]:
        with self._lock:
            if wallet_id is None:
                return list(self._entries)
            return [e for e in self._entries if e.wallet_id == wallet_id]

    def find_entry_by_idempotency(self, key: str) -> Optional[LedgerEntry]:
        with self._lock:
            return self._keys.get(key)

    # -- events -----------------------------------------------------------
    def record_event(self, event_id: str, payload: Dict[str, object]) -> bool:
        with self._lock:
            if event_id in self._events:
                return False
            self._events[event_id] = dict(payload)
            return True

    def list_events(self, resource_id: Optional[str] = None) -> List[Dict[str, object]]:
        with self._lock:
            rows = list(self._events.values())
        if resource_id is None:
            return [dict(r) for r in rows]
        return [dict(r) for r in rows if r.get("resource_id") == resource_id]

    # -- cursors and tracker state ---------------------------------------
    def set_cursor(self, key: str, value: Dict[str, object]) -> None:
        with self._lock:
            self._cursors[key] = dict(value)

    def get_cursor(self, key: str) -> Optional[Dict[str, object]]:
        with self._lock:
            value = self._cursors.get(key)
            return dict(value) if value else None

    def save_usage_state(self, resource_id: str, state: Dict[str, object]) -> None:
        with self._lock:
            self._usage[resource_id] = json.loads(json.dumps(state))

    def load_usage_state(self, resource_id: str) -> Optional[Dict[str, object]]:
        with self._lock:
            state = self._usage.get(resource_id)
            return json.loads(json.dumps(state)) if state else None

    def list_usage_states(self) -> List[Dict[str, object]]:
        with self._lock:
            return [json.loads(json.dumps(v)) for v in self._usage.values()]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets (
    wallet_id TEXT PRIMARY KEY,
    owner_id TEXT UNIQUE NOT NULL,
    balance_microtokens INTEGER NOT NULL DEFAULT 0 CHECK (balance_microtokens >= 0),
    version INTEGER NOT NULL DEFAULT 0,
    frozen INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    entry_id TEXT PRIMARY KEY,
    wallet_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    entry_type TEXT NOT NULL,
    amount_microtokens INTEGER NOT NULL,
    balance_after_microtokens INTEGER NOT NULL,
    idempotency_key TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL,
    resource_id TEXT,
    resource_type TEXT,
    interval_start TEXT,
    interval_end TEXT,
    pricing_version TEXT,
    actor TEXT,
    reason TEXT,
    arrears_microtokens INTEGER NOT NULL DEFAULT 0,
    metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS usage_events (
    event_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cursors (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage_state (
    resource_id TEXT PRIMARY KEY,
    state TEXT NOT NULL
);
"""


class SQLiteStorage:
    """Durable adapter used by the standalone demo and the local test schema.

    Member 5 owns the production PostgreSQL migrations; this schema keeps the
    same columns and the same uniqueness rules so the swap is mechanical.
    """

    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.RLock()
        self._depth = 0
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
            except BaseException:
                self._conn.execute("ROLLBACK")
                self._depth = 0
                raise
            else:
                self._conn.execute("COMMIT")
                self._depth = 0

    def create_wallet(self, wallet_id: str, owner_id: str, created_at: datetime) -> WalletRecord:
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO wallets (wallet_id, owner_id, balance_microtokens, version,"
                    " frozen, created_at) VALUES (?,?,0,0,0,?)",
                    (wallet_id, owner_id, created_at.isoformat()),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(f"wallet/owner already exists: {exc}") from exc
            rec = self.get_wallet(wallet_id)
            assert rec is not None
            return rec

    def _row_to_wallet(self, row: tuple) -> WalletRecord:
        return WalletRecord(
            wallet_id=row[0],
            owner_id=row[1],
            balance_microtokens=row[2],
            version=row[3],
            frozen=bool(row[4]),
            created_at=datetime.fromisoformat(row[5]),
        )

    def get_wallet(self, wallet_id: str) -> Optional[WalletRecord]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT wallet_id, owner_id, balance_microtokens, version, frozen, created_at"
                " FROM wallets WHERE wallet_id = ?",
                (wallet_id,),
            )
            row = cur.fetchone()
            return self._row_to_wallet(row) if row else None

    def get_wallet_by_owner(self, owner_id: str) -> Optional[WalletRecord]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT wallet_id, owner_id, balance_microtokens, version, frozen, created_at"
                " FROM wallets WHERE owner_id = ?",
                (owner_id,),
            )
            row = cur.fetchone()
            return self._row_to_wallet(row) if row else None

    def update_wallet(
        self,
        wallet_id: str,
        balance_microtokens: int,
        expected_version: int,
        frozen: Optional[bool] = None,
    ) -> WalletRecord:
        with self._lock:
            if balance_microtokens < 0:
                raise StorageError("wallet balance may not go negative")
            cur = self._conn.execute(
                "UPDATE wallets SET balance_microtokens = ?, version = version + 1,"
                " frozen = COALESCE(?, frozen)"
                " WHERE wallet_id = ? AND version = ?",
                (
                    balance_microtokens,
                    None if frozen is None else int(frozen),
                    wallet_id,
                    expected_version,
                ),
            )
            if cur.rowcount == 0:
                rec = self.get_wallet(wallet_id)
                if rec is None:
                    raise StorageError(f"wallet {wallet_id} not found")
                raise ConcurrencyError(
                    f"wallet {wallet_id} version {rec.version} != expected {expected_version}"
                )
            rec = self.get_wallet(wallet_id)
            assert rec is not None
            return rec

    def append_ledger_entry(self, entry: LedgerEntry) -> bool:
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO ledger_entries (entry_id, wallet_id, owner_id, entry_type,"
                    " amount_microtokens, balance_after_microtokens, idempotency_key, created_at,"
                    " resource_id, resource_type, interval_start, interval_end, pricing_version,"
                    " actor, reason, arrears_microtokens, metadata)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    _entry_to_row(entry),
                )
            except sqlite3.IntegrityError:
                return False
            return True

    def list_ledger_entries(self, wallet_id: Optional[str] = None) -> List[LedgerEntry]:
        with self._lock:
            sql = (
                "SELECT entry_id, wallet_id, owner_id, entry_type, amount_microtokens,"
                " balance_after_microtokens, idempotency_key, created_at, resource_id,"
                " resource_type, interval_start, interval_end, pricing_version, actor, reason,"
                " arrears_microtokens, metadata FROM ledger_entries"
            )
            params: tuple = ()
            if wallet_id is not None:
                sql += " WHERE wallet_id = ?"
                params = (wallet_id,)
            sql += " ORDER BY created_at ASC, rowid ASC"
            return [_row_to_entry(row) for row in self._conn.execute(sql, params)]

    def find_entry_by_idempotency(self, key: str) -> Optional[LedgerEntry]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT entry_id, wallet_id, owner_id, entry_type, amount_microtokens,"
                " balance_after_microtokens, idempotency_key, created_at, resource_id,"
                " resource_type, interval_start, interval_end, pricing_version, actor, reason,"
                " arrears_microtokens, metadata FROM ledger_entries WHERE idempotency_key = ?",
                (key,),
            )
            row = cur.fetchone()
            return _row_to_entry(row) if row else None

    def record_event(self, event_id: str, payload: Dict[str, object]) -> bool:
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO usage_events (event_id, payload) VALUES (?,?)",
                    (event_id, json.dumps(payload, sort_keys=True, default=str)),
                )
            except sqlite3.IntegrityError:
                return False
            return True

    def list_events(self, resource_id: Optional[str] = None) -> List[Dict[str, object]]:
        with self._lock:
            rows = [
                json.loads(row[0])
                for row in self._conn.execute("SELECT payload FROM usage_events")
            ]
        if resource_id is None:
            return rows
        return [r for r in rows if r.get("resource_id") == resource_id]

    def set_cursor(self, key: str, value: Dict[str, object]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO cursors (key, value) VALUES (?,?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, sort_keys=True, default=str)),
            )

    def get_cursor(self, key: str) -> Optional[Dict[str, object]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM cursors WHERE key = ?", (key,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def save_usage_state(self, resource_id: str, state: Dict[str, object]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage_state (resource_id, state) VALUES (?,?)"
                " ON CONFLICT(resource_id) DO UPDATE SET state = excluded.state",
                (resource_id, json.dumps(state, sort_keys=True, default=str)),
            )

    def load_usage_state(self, resource_id: str) -> Optional[Dict[str, object]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT state FROM usage_state WHERE resource_id = ?", (resource_id,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def list_usage_states(self) -> List[Dict[str, object]]:
        with self._lock:
            return [
                json.loads(row[0])
                for row in self._conn.execute("SELECT state FROM usage_state")
            ]


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 timestamp and normalise it to aware UTC."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
