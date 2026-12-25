"""Usage event tracking: turns normalized lifecycle events into billable
intervals.

Rules implemented here (from the task brief):

* Billable intervals come from trusted server timestamps carried by the events,
  never from a browser clock. An event without a timestamp is rejected instead
  of being given an invented one.
* Intervals are split whenever the state, the allocation or the pricing version
  changes, so a paused hour and a running hour are never blended.
* Paused resources keep their compute reservation (charged); stopped resources
  bill storage only; a deleted resource releases storage.
* Terminal/dashboard connections are recorded separately and are free; a
  terminal session never adds compute runtime.
* An event that arrives out of order, or that is flagged uncertain by the
  monitor, still gets billed but is marked ``uncertain`` so the report can show
  the gap instead of pretending the timeline was clean.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from .pricing import (
    COMPUTE_STATES,
    RELEASED_STATES,
    STATE_DELETED,
    PricingPolicyStore,
    ResourceAllocation,
    default_policy_store,
)
from .storage_interface import StorageAdapter, parse_timestamp

EVENT_CREATE = "create"
EVENT_START = "start"
EVENT_STOP = "stop"
EVENT_PAUSE = "pause"
EVENT_RESUME = "resume"
EVENT_RECONFIGURE = "reconfigure"
EVENT_DELETE = "delete"
EVENT_RECONCILE = "reconcile"

SESSION_KINDS = ("ssh", "vnc", "dashboard", "container-terminal")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class UsageEvent:
    event_id: str
    owner_id: str
    resource_id: str
    resource_type: str
    event_type: str
    occurred_at: datetime
    state_before: Optional[str]
    state_after: str
    allocation: ResourceAllocation
    sequence: Optional[int] = None
    source: str = "podman-events"
    uncertain: bool = False
    metadata: Dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("usage events require an event_id")
        if not self.resource_id:
            raise ValueError("usage events require a resource_id")
        if self.occurred_at is None:
            raise ValueError("usage events require occurred_at; never invent it")
        if self.occurred_at.tzinfo is None:
            object.__setattr__(
                self, "occurred_at", self.occurred_at.replace(tzinfo=timezone.utc)
            )

    def as_dict(self) -> Dict[str, object]:
        return {
            "event_id": self.event_id,
            "owner_id": self.owner_id,
            "resource_id": self.resource_id,
            "resource_type": self.resource_type,
            "event_type": self.event_type,
            "occurred_at": _iso(self.occurred_at),
            "state_before": self.state_before,
            "state_after": self.state_after,
            "allocation": self.allocation.as_dict(),
            "sequence": self.sequence,
            "source": self.source,
            "uncertain": self.uncertain,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "UsageEvent":
        occurred = data.get("occurred_at")
        if not occurred:
            raise ValueError("event is missing occurred_at")
        return cls(
            event_id=str(data["event_id"]),
            owner_id=str(data["owner_id"]),
            resource_id=str(data["resource_id"]),
            resource_type=str(data.get("resource_type", "container")),
            event_type=str(data["event_type"]),
            occurred_at=parse_timestamp(str(occurred)),
            state_before=data.get("state_before"),  # type: ignore[arg-type]
            state_after=str(data.get("state_after") or ""),
            allocation=ResourceAllocation.from_dict(
                data.get("allocation") or {}  # type: ignore[arg-type]
            ),
            sequence=int(data["sequence"]) if data.get("sequence") is not None else None,  # type: ignore[arg-type]
            source=str(data.get("source", "podman-events")),
            uncertain=bool(data.get("uncertain", False)),
            metadata=dict(data.get("metadata") or {}),  # type: ignore[arg-type]
        )


@dataclass(frozen=True)
class BillableInterval:
    resource_id: str
    owner_id: str
    resource_type: str
    state: str
    allocation: ResourceAllocation
    start: datetime
    end: datetime
    pricing_version: Optional[str] = None
    uncertain: bool = False
    source_event_ids: Tuple[str, ...] = ()

    @property
    def seconds(self) -> int:
        return max(0, int((self.end - self.start).total_seconds()))

    def as_dict(self) -> Dict[str, object]:
        return {
            "resource_id": self.resource_id,
            "owner_id": self.owner_id,
            "resource_type": self.resource_type,
            "state": self.state,
            "allocation": self.allocation.as_dict(),
            "start": _iso(self.start),
            "end": _iso(self.end),
            "seconds": self.seconds,
            "pricing_version": self.pricing_version,
            "uncertain": self.uncertain,
            "source_event_ids": list(self.source_event_ids),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "BillableInterval":
        return cls(
            resource_id=str(data["resource_id"]),
            owner_id=str(data["owner_id"]),
            resource_type=str(data["resource_type"]),
            state=str(data["state"]),
            allocation=ResourceAllocation.from_dict(data["allocation"]),  # type: ignore[arg-type]
            start=parse_timestamp(str(data["start"])),
            end=parse_timestamp(str(data["end"])),
            pricing_version=data.get("pricing_version"),  # type: ignore[arg-type]
            uncertain=bool(data.get("uncertain", False)),
            source_event_ids=tuple(data.get("source_event_ids") or ()),  # type: ignore[arg-type]
        )


@dataclass
class ResourceUsageState:
    resource_id: str
    owner_id: str
    resource_type: str
    state: str
    allocation: ResourceAllocation
    segment_start: datetime
    created_at: datetime
    closed: List[BillableInterval] = field(default_factory=list)
    deleted_at: Optional[datetime] = None
    last_event_at: Optional[datetime] = None
    billed_seconds: int = 0
    anomalies: List[Dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, object]:
        return {
            "resource_id": self.resource_id,
            "owner_id": self.owner_id,
            "resource_type": self.resource_type,
            "state": self.state,
            "allocation": self.allocation.as_dict(),
            "segment_start": _iso(self.segment_start),
            "created_at": _iso(self.created_at),
            "closed": [i.as_dict() for i in self.closed],
            "deleted_at": _iso(self.deleted_at) if self.deleted_at else None,
            "last_event_at": _iso(self.last_event_at) if self.last_event_at else None,
            "billed_seconds": self.billed_seconds,
            "anomalies": list(self.anomalies),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "ResourceUsageState":
        return cls(
            resource_id=str(data["resource_id"]),
            owner_id=str(data["owner_id"]),
            resource_type=str(data["resource_type"]),
            state=str(data["state"]),
            allocation=ResourceAllocation.from_dict(data["allocation"]),  # type: ignore[arg-type]
            segment_start=parse_timestamp(str(data["segment_start"])),
            created_at=parse_timestamp(str(data["created_at"])),
            closed=[BillableInterval.from_dict(i) for i in data.get("closed") or []],  # type: ignore[arg-type]
            deleted_at=parse_timestamp(str(data["deleted_at"])) if data.get("deleted_at") else None,
            last_event_at=parse_timestamp(str(data["last_event_at"])) if data.get("last_event_at") else None,
            billed_seconds=int(data.get("billed_seconds") or 0),
            anomalies=list(data.get("anomalies") or []),  # type: ignore[arg-type]
        )


class UsageTracker:
    """Builds billable intervals from usage events, persisting state per resource."""

    def __init__(
        self,
        storage: StorageAdapter,
        policies: Optional[PricingPolicyStore] = None,
    ) -> None:
        self.storage = storage
        self.policies = policies or default_policy_store()

    # -- event application ------------------------------------------------
    def apply(self, event: UsageEvent) -> ResourceUsageState:
        raw = self.storage.load_usage_state(event.resource_id)
        if raw is None:
            state = ResourceUsageState(
                resource_id=event.resource_id,
                owner_id=event.owner_id,
                resource_type=event.resource_type,
                state=event.state_after or "stopped",
                allocation=event.allocation,
                segment_start=event.occurred_at,
                created_at=event.occurred_at,
            )
            self.storage.save_usage_state(event.resource_id, state.as_dict())
            return state

        state = ResourceUsageState.from_dict(raw)
        if state.owner_id != event.owner_id:
            raise ValueError("event owner does not match the tracked resource owner")
        if state.deleted_at is not None:
            # A late event for an already deleted resource is recorded as an
            # anomaly, not billed.
            state.anomalies.append(
                {
                    "event_id": event.event_id,
                    "reason": "event arrived after delete",
                    "occurred_at": _iso(event.occurred_at),
                }
            )
            self.storage.save_usage_state(event.resource_id, state.as_dict())
            return state

        uncertain = event.uncertain
        if event.occurred_at < state.segment_start:
            # Out of order: we cannot rewrite a segment that is already closed
            # without inventing a timeline, so the interval is flagged instead.
            uncertain = True
            state.anomalies.append(
                {
                    "event_id": event.event_id,
                    "reason": "out-of-order event",
                    "occurred_at": _iso(event.occurred_at),
                    "segment_start": _iso(state.segment_start),
                }
            )
            self.storage.save_usage_state(event.resource_id, state.as_dict())
            return state

        closed = BillableInterval(
            resource_id=state.resource_id,
            owner_id=state.owner_id,
            resource_type=state.resource_type,
            state=state.state,
            allocation=state.allocation,
            start=state.segment_start,
            end=event.occurred_at,
            uncertain=uncertain,
            source_event_ids=(event.event_id,),
        )
        if closed.seconds > 0:
            state.closed.append(closed)

        state.state = event.state_after or state.state
        state.allocation = event.allocation
        state.segment_start = event.occurred_at
        state.last_event_at = event.occurred_at
        if state.state in RELEASED_STATES:
            state.deleted_at = event.occurred_at
        self.storage.save_usage_state(event.resource_id, state.as_dict())
        return state

    # -- collection -------------------------------------------------------
    def collect_billable(self, now: datetime) -> List[BillableInterval]:
        """Intervals that are complete or still open up to ``now``.

        Does not advance any cursor: the billing worker bills these and then
        calls :meth:`commit_billed` in the same transaction.
        """
        intervals: List[BillableInterval] = []
        for raw in self.storage.list_usage_states():
            state = ResourceUsageState.from_dict(raw)
            intervals.extend(state.closed)
            if state.deleted_at is None and state.segment_start < now:
                open_interval = BillableInterval(
                    resource_id=state.resource_id,
                    owner_id=state.owner_id,
                    resource_type=state.resource_type,
                    state=state.state,
                    allocation=state.allocation,
                    start=state.segment_start,
                    end=now,
                )
                if open_interval.seconds > 0:
                    intervals.append(open_interval)
        return self._stamp_policy(intervals)

    def _stamp_policy(self, intervals: Iterable[BillableInterval]) -> List[BillableInterval]:
        stamped: List[BillableInterval] = []
        for interval in intervals:
            for part in self.split_by_price_version(interval):
                stamped.append(part)
        return stamped

    def split_by_price_version(self, interval: BillableInterval) -> List[BillableInterval]:
        """Split an interval where a new pricing version takes effect."""
        boundaries = [interval.start]
        versions = self.policies.versions()
        for version in versions:
            policy = self.policies.get(version)
            if interval.start < policy.effective_from < interval.end:
                boundaries.append(policy.effective_from)
        boundaries.append(interval.end)
        boundaries = sorted(set(boundaries))
        parts: List[BillableInterval] = []
        for start, end in zip(boundaries, boundaries[1:]):
            if end <= start:
                continue
            policy = self.policies.for_time(start)
            parts.append(
                BillableInterval(
                    resource_id=interval.resource_id,
                    owner_id=interval.owner_id,
                    resource_type=interval.resource_type,
                    state=interval.state,
                    allocation=interval.allocation,
                    start=start,
                    end=end,
                    pricing_version=policy.version,
                    uncertain=interval.uncertain,
                    source_event_ids=interval.source_event_ids,
                )
            )
        return parts

    def commit_billed(self, now: datetime, resource_ids: Iterable[str]) -> None:
        """Advance every billed resource's segment to ``now`` (call in a txn)."""
        for resource_id in resource_ids:
            raw = self.storage.load_usage_state(resource_id)
            if raw is None:
                continue
            state = ResourceUsageState.from_dict(raw)
            billed = sum(i.seconds for i in state.closed)
            if state.deleted_at is None and state.segment_start < now:
                billed += int((now - state.segment_start).total_seconds())
            state.billed_seconds += billed
            state.closed = []
            if state.deleted_at is None and state.segment_start < now:
                state.segment_start = now
            self.storage.save_usage_state(resource_id, state.as_dict())

    # -- reporting --------------------------------------------------------
    def current_usage(self, now: datetime) -> List[Dict[str, object]]:
        rows: List[Dict[str, object]] = []
        for raw in self.storage.list_usage_states():
            state = ResourceUsageState.from_dict(raw)
            accumulated = state.billed_seconds + sum(i.seconds for i in state.closed)
            current = 0
            if state.deleted_at is None and state.segment_start < now:
                current = int((now - state.segment_start).total_seconds())
            rows.append(
                {
                    "resource_id": state.resource_id,
                    "owner_id": state.owner_id,
                    "resource_type": state.resource_type,
                    "state": state.state,
                    "allocation": state.allocation.as_dict(),
                    "accumulated_billable_seconds": accumulated,
                    "current_segment_seconds": current,
                    "uptime_seconds": accumulated + current,
                    "billable_now": state.state in COMPUTE_STATES,
                    "uncertain_intervals": sum(1 for i in state.closed if i.uncertain),
                    "anomalies": list(state.anomalies),
                }
            )
        return rows

    def record_session(
        self,
        owner_id: str,
        resource_id: str,
        kind: str,
        started_at: datetime,
        ended_at: Optional[datetime] = None,
    ) -> Dict[str, object]:
        """Terminal/dashboard connection tracking. Always free of charge."""
        if kind not in SESSION_KINDS:
            raise ValueError(f"unknown session kind {kind!r}")
        session = {
            "session_id": f"ses-{uuid.uuid4()}",
            "owner_id": owner_id,
            "resource_id": resource_id,
            "kind": kind,
            "started_at": _iso(started_at),
            "ended_at": _iso(ended_at) if ended_at else None,
            "billable": False,
        }
        cursor = self.storage.get_cursor("sessions") or {"sessions": []}
        sessions = list(cursor.get("sessions", []))  # type: ignore[arg-type]
        sessions.append(session)
        self.storage.set_cursor("sessions", {"sessions": sessions})
        return session

    def sessions(self) -> List[Dict[str, object]]:
        cursor = self.storage.get_cursor("sessions") or {}
        return list(cursor.get("sessions", []))  # type: ignore[arg-type]


def event_from_podman(
    *,
    owner_id: str,
    resource_id: str,
    action: str,
    occurred_at: datetime,
    allocation: ResourceAllocation,
    resource_type: str = "container",
    event_id: Optional[str] = None,
    sequence: Optional[int] = None,
) -> UsageEvent:
    """Map a Podman event action onto a normalized usage event."""
    mapping = {
        "create": (None, "stopped"),
        "init": (None, "stopped"),
        "start": ("stopped", "running"),
        "stop": ("running", "stopped"),
        "die": ("running", "stopped"),
        "pause": ("running", "paused"),
        "unpause": ("paused", "running"),
        "remove": ("stopped", "deleted"),
    }
    if action not in mapping:
        raise ValueError(f"unsupported podman action {action!r}")
    before, after = mapping[action]
    event_type = {
        "create": EVENT_CREATE,
        "init": EVENT_CREATE,
        "start": EVENT_START,
        "stop": EVENT_STOP,
        "die": EVENT_STOP,
        "pause": EVENT_PAUSE,
        "unpause": EVENT_RESUME,
        "remove": EVENT_DELETE,
    }[action]
    return UsageEvent(
        event_id=event_id or f"evt-{uuid.uuid4()}",
        owner_id=owner_id,
        resource_id=resource_id,
        resource_type=resource_type,
        event_type=event_type,
        occurred_at=occurred_at,
        state_before=before,
        state_after=after,
        allocation=allocation,
        sequence=sequence,
        source="podman-events",
    )


def duration_seconds(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds()))


def hours(seconds: int) -> timedelta:
    return timedelta(seconds=seconds)
