"""Durable usage-event consumption with deduplication.

The consumer is the only place that writes usage events into the tracker. It
guarantees:

* an event id is applied at most once (the storage adapter enforces the unique
  key, and the whole apply runs inside one transaction);
* the last accepted sequence and timestamp per resource are persisted so a
  restart resumes from the right point instead of replaying history;
* an event that cannot be parsed or that has no timestamp is rejected and
  reported, never silently dropped or given an invented time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from .storage_interface import StorageAdapter, parse_timestamp
from .usage_tracker import UsageEvent, UsageTracker


@dataclass(frozen=True)
class ConsumeResult:
    event_id: str
    status: str  # applied | duplicate | rejected
    detail: str = ""
    resource_id: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "event_id": self.event_id,
            "status": self.status,
            "detail": self.detail,
            "resource_id": self.resource_id,
        }


class EventConsumer:
    def __init__(self, storage: StorageAdapter, tracker: UsageTracker) -> None:
        self.storage = storage
        self.tracker = tracker

    def consume(self, event: UsageEvent) -> ConsumeResult:
        with self.storage.transaction():
            accepted = self.storage.record_event(event.event_id, event.as_dict())
            if not accepted:
                return ConsumeResult(
                    event_id=event.event_id,
                    status="duplicate",
                    detail="event_id already consumed",
                    resource_id=event.resource_id,
                )
            try:
                self.tracker.apply(event)
            except Exception as exc:  # noqa: BLE001 - surfaced to the caller
                raise
            cursor = self.storage.get_cursor(self._cursor_key(event.resource_id)) or {}
            last_seq = cursor.get("last_sequence")
            if event.sequence is not None and (
                last_seq is None or event.sequence > int(last_seq)  # type: ignore[arg-type]
            ):
                last_seq = event.sequence
            self.storage.set_cursor(
                self._cursor_key(event.resource_id),
                {
                    "last_sequence": last_seq,
                    "last_occurred_at": event.occurred_at.isoformat(),
                    "last_event_id": event.event_id,
                },
            )
        return ConsumeResult(
            event_id=event.event_id, status="applied", resource_id=event.resource_id
        )

    def consume_dict(self, payload: Dict[str, object]) -> ConsumeResult:
        try:
            event = UsageEvent.from_dict(payload)
        except (KeyError, ValueError, TypeError) as exc:
            return ConsumeResult(
                event_id=str(payload.get("event_id", "")),
                status="rejected",
                detail=f"invalid event: {exc}",
                resource_id=str(payload.get("resource_id", "")),
            )
        return self.consume(event)

    def consume_batch(self, events: Iterable[Dict[str, object]]) -> List[ConsumeResult]:
        return [self.consume_dict(e) for e in events]

    def cursor_for(self, resource_id: str) -> Optional[Dict[str, object]]:
        cursor = self.storage.get_cursor(self._cursor_key(resource_id))
        if cursor is None:
            return None
        out = dict(cursor)
        if out.get("last_occurred_at"):
            out["last_occurred_at"] = parse_timestamp(str(out["last_occurred_at"])).isoformat()
        return out

    def unconsumed_gap(self, resource_id: str, events: Iterable[UsageEvent]) -> List[str]:
        """Event ids that would be rejected because they precede the cursor."""
        cursor = self.storage.get_cursor(self._cursor_key(resource_id)) or {}
        last_seq = cursor.get("last_sequence")
        if last_seq is None:
            return []
        return [
            e.event_id
            for e in events
            if e.sequence is not None and e.sequence <= int(last_seq)  # type: ignore[arg-type]
        ]

    @staticmethod
    def _cursor_key(resource_id: str) -> str:
        return f"cursor:resource:{resource_id}"


def events_from_fixture(payload: Dict[str, object]) -> List[Dict[str, object]]:
    """Accept either a list of events or ``{"events": [...]}``."""
    if "events" in payload:
        return list(payload["events"])  # type: ignore[arg-type]
    return [payload]


def now_from(payload: Dict[str, object]) -> Optional[datetime]:
    value = payload.get("now")
    return parse_timestamp(str(value)) if value else None
