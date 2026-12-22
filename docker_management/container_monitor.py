"""Container monitor: Podman events plus periodic inspect reconciliation.

The monitor is the bridge between the container runtime and the billing engine.
It emits normalized usage-event dictionaries in the agreed shape
(``event_id``, ``owner_id``, ``resource_id``, ``resource_type``, ``event_type``,
``occurred_at``, ``state_before``/``state_after``, ``allocation``, ``sequence``,
``source``) which :class:`billing.event_consumer.EventConsumer` consumes.

Two independent sources, on purpose:

* ``podman events`` gives the exact transition time for start/stop/pause/remove;
* a periodic ``ps`` + ``inspect`` sweep catches anything the event stream missed
  (a crashed monitor, a reboot, an event lost while the service was down).

When reconciliation discovers a state change whose transition time is unknown,
the emitted event is flagged ``uncertain`` instead of inventing a timestamp. The
billing engine bills the interval but reports it as uncertain.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence

try:
    from .runtime_interface import Allocation, PodmanError, utcnow
except ImportError:  # direct import
    from runtime_interface import Allocation, PodmanError, utcnow  # type: ignore

EVENT_MAP = {
    "create": ("create", None, "stopped"),
    "init": ("create", None, "stopped"),
    "start": ("start", "stopped", "running"),
    "stop": ("stop", "running", "stopped"),
    "die": ("stop", "running", "stopped"),
    "pause": ("pause", "running", "paused"),
    "unpause": ("resume", "paused", "running"),
    "remove": ("delete", "stopped", "deleted"),
}

STATE_MAP = {
    "created": "stopped",
    "configured": "stopped",
    "exited": "stopped",
    "stopped": "stopped",
    "running": "running",
    "paused": "paused",
    "dead": "failed",
    "removing": "deleting",
}


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class MonitoredContainer:
    platform_id: str
    engine_id: str
    owner_id: str
    name: str
    state: str
    allocation: Allocation
    started_at: Optional[datetime]


class ContainerMonitorAdapter:
    def __init__(
        self,
        runtime: object,
        owner_id: str,
        tenant_id: str,
        *,
        default_allocation: Optional[Allocation] = None,
        event_source: str = "podman-events",
    ) -> None:
        self.runtime = runtime
        self.owner_id = owner_id
        self.tenant_id = tenant_id
        self.default_allocation = default_allocation or Allocation(cpu=1, ram_mib=512, disk_gib=1)
        self.event_source = event_source
        self._sequence = 0
        self._seen: set = set()

    # -- event stream -----------------------------------------------------
    def poll_events(self, since: Optional[str] = None) -> List[Dict[str, object]]:
        args = ["events", "--format", "json", "--stream=false"]
        if since:
            args.extend(["--since", since])
        result = self.runtime.run(args)
        if not result.ok:
            raise PodmanError("podman events failed", detail=result.stderr[:300])
        events: List[Dict[str, object]] = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            event = self._normalise_event(payload)
            if event:
                events.append(event)
        return events

    def _normalise_event(self, payload: Dict[str, object]) -> Optional[Dict[str, object]]:
        action = str(payload.get("Action") or payload.get("Status") or "").lower()
        if action not in EVENT_MAP:
            return None
        attributes = payload.get("Actor", {}).get("Attributes", {}) if isinstance(payload.get("Actor"), dict) else {}
        owner_id = str(attributes.get("chmod777.owner") or self.owner_id)
        platform_id = str(attributes.get("chmod777.platform_id") or payload.get("id") or "")
        if owner_id != self.owner_id:
            return None  # never emit usage for another tenant's container
        if not platform_id:
            return None
        occurred = _parse_time(payload.get("time") or payload.get("Time")) or utcnow()
        event_type, before, after = EVENT_MAP[action]
        self._sequence += 1
        event_id = f"pev-{platform_id}-{action}-{int(occurred.timestamp())}-{self._sequence}"
        if event_id in self._seen:
            return None
        self._seen.add(event_id)
        return {
            "event_id": event_id,
            "owner_id": owner_id,
            "resource_id": platform_id,
            "resource_type": "container",
            "event_type": event_type,
            "occurred_at": occurred.isoformat(),
            "state_before": before,
            "state_after": after,
            "allocation": self.default_allocation.as_dict(),
            "sequence": self._sequence,
            "source": self.event_source,
            "uncertain": False,
            "metadata": {"engine_id": str(payload.get("id") or "")},
        }

    # -- reconciliation ---------------------------------------------------
    def snapshot(self) -> List[MonitoredContainer]:
        result = self.runtime.run(["ps", "--all", "--format", "json"])
        if not result.ok:
            raise PodmanError("podman ps failed", detail=result.stderr[:300])
        try:
            rows = json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise PodmanError("podman ps returned unparsable JSON", detail=str(exc)) from exc
        containers: List[MonitoredContainer] = []
        for row in rows:
            labels = row.get("Labels") or {}
            owner = str(labels.get("chmod777.owner") or "")
            platform_id = str(labels.get("chmod777.platform_id") or "")
            if owner != self.owner_id or not platform_id:
                continue
            state = STATE_MAP.get(str(row.get("State") or "").lower(), "stopped")
            containers.append(
                MonitoredContainer(
                    platform_id=platform_id,
                    engine_id=str(row.get("Id") or row.get("ID") or ""),
                    owner_id=owner,
                    name=str(row.get("Names") or row.get("Name") or ""),
                    state=state,
                    allocation=self.default_allocation,
                    started_at=_parse_time(row.get("StartedAt")),
                )
            )
        return containers

    def reconcile(
        self,
        known_states: Optional[Dict[str, str]] = None,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, object]]:
        """Emit events for state drift the event stream did not report."""
        moment = now or utcnow()
        known_states = known_states or {}
        events: List[Dict[str, object]] = []
        for container in self.snapshot():
            previous = known_states.get(container.platform_id)
            if previous is None or previous == container.state:
                continue
            event_type = {
                ("stopped", "running"): "start",
                ("running", "stopped"): "stop",
                ("running", "paused"): "pause",
                ("paused", "running"): "resume",
                ("stopped", "deleted"): "delete",
                ("running", "failed"): "stop",
            }.get((previous, container.state), "reconcile")
            self._sequence += 1
            events.append(
                {
                    "event_id": f"rec-{container.platform_id}-{event_type}-{int(moment.timestamp())}-{self._sequence}",
                    "owner_id": container.owner_id,
                    "resource_id": container.platform_id,
                    "resource_type": "container",
                    "event_type": event_type,
                    "occurred_at": moment.isoformat(),
                    "state_before": previous,
                    "state_after": container.state,
                    "allocation": container.allocation.as_dict(),
                    "sequence": self._sequence,
                    "source": "reconcile",
                    "uncertain": True,
                    "metadata": {
                        "engine_id": container.engine_id,
                        "note": "state change detected by reconciliation; exact transition time unknown",
                    },
                }
            )
        return events

    def poll(self, known_states: Optional[Dict[str, str]] = None, now: Optional[datetime] = None) -> List[Dict[str, object]]:
        events = self.poll_events()
        events.extend(self.reconcile(known_states=known_states, now=now))
        return events

    # -- reporting --------------------------------------------------------
    def current_states(self) -> Dict[str, str]:
        return {c.platform_id: c.state for c in self.snapshot()}


def events_to_dicts(events: Iterable[Dict[str, object]]) -> List[Dict[str, object]]:
    return [dict(e) for e in events]
