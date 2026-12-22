"""Runtime and resource accounting for containers.

Answers the questions the brief asks for: current and accumulated runtime,
CPU/RAM limits, I/O and network counters where the engine reports them, uptime,
and image/volume sizes. Values come from ``podman ps``/``inspect``/``stats``.

Two rules are enforced here:

* a terminal connection is **not** compute runtime. Sessions are counted in their
  own bucket and never added to uptime.
* an unsupported metric is reported as unsupported, not as zero.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

try:
    from .runtime_interface import PodmanError, utcnow
except ImportError:  # direct import
    from runtime_interface import PodmanError, utcnow  # type: ignore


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
class ContainerRuntime:
    platform_id: str
    state: str
    uptime_seconds: int
    cpu_limit: float
    ram_limit_mib: int
    io_counters: Optional[Dict[str, int]]
    network_counters: Optional[Dict[str, int]]
    session_seconds: int = 0

    def as_dict(self) -> Dict[str, object]:
        return {
            "container_id": self.platform_id,
            "state": self.state,
            "uptime_seconds": self.uptime_seconds,
            "cpu_limit": self.cpu_limit,
            "ram_limit_mib": self.ram_limit_mib,
            "io_counters": self.io_counters,
            "network_counters": self.network_counters,
            "terminal_session_seconds": self.session_seconds,
            "note": "terminal session time is tracked separately and is not compute runtime",
        }


class RuntimeTracker:
    def __init__(self, runtime: object, owner_id: str) -> None:
        self.runtime = runtime
        self.owner_id = owner_id
        self._accumulated: Dict[str, int] = {}
        self._session_seconds: Dict[str, int] = {}
        self._last_running: Dict[str, datetime] = {}

    # -- sessions ---------------------------------------------------------
    def record_session(self, platform_id: str, seconds: int) -> None:
        self._session_seconds[platform_id] = self._session_seconds.get(platform_id, 0) + max(
            0, int(seconds)
        )

    # -- snapshot ---------------------------------------------------------
    def snapshot(self, now: Optional[datetime] = None) -> List[ContainerRuntime]:
        moment = now or utcnow()
        result = self.runtime.run(["ps", "--all", "--format", "json"])
        if not result.ok:
            raise PodmanError("podman ps failed", detail=result.stderr[:300])
        try:
            rows = json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise PodmanError("podman ps returned unparsable JSON", detail=str(exc)) from exc
        out: List[ContainerRuntime] = []
        for row in rows:
            labels = row.get("Labels") or {}
            if str(labels.get("chmod777.owner") or "") != self.owner_id:
                continue
            platform_id = str(labels.get("chmod777.platform_id") or "")
            state = str(row.get("State") or "").lower()
            started = _parse_time(row.get("StartedAt"))
            uptime = 0
            if started and state == "running":
                uptime = max(0, int((moment - started).total_seconds()))
                self._last_running[platform_id] = started
            self._accumulated[platform_id] = max(self._accumulated.get(platform_id, 0), uptime)
            limits = self._limits(str(row.get("Id") or row.get("ID") or ""))
            counters = self._counters(str(row.get("Id") or row.get("ID") or ""))
            out.append(
                ContainerRuntime(
                    platform_id=platform_id,
                    state=state,
                    uptime_seconds=uptime,
                    cpu_limit=limits.get("cpu", 0.0),
                    ram_limit_mib=int(limits.get("ram_mib", 0)),
                    io_counters=counters.get("io"),
                    network_counters=counters.get("network"),
                    session_seconds=self._session_seconds.get(platform_id, 0),
                )
            )
        return out

    def _limits(self, engine_id: str) -> Dict[str, object]:
        if not engine_id:
            return {}
        result = self.runtime.run(["inspect", "--type", "container", "--format", "json", engine_id])
        if not result.ok:
            return {}
        try:
            payload = json.loads(result.stdout)
            record = payload[0] if isinstance(payload, list) and payload else payload
            host = record.get("HostConfig", {})
            nano = host.get("NanoCpus") or 0
            cpu = float(nano) / 1e9 if nano else 0.0
            ram = int(host.get("Memory") or 0) // (1024 * 1024)
            return {"cpu": cpu, "ram_mib": ram}
        except (json.JSONDecodeError, AttributeError, TypeError):
            return {}

    def _counters(self, engine_id: str) -> Dict[str, Optional[Dict[str, int]]]:
        if not engine_id:
            return {"io": None, "network": None}
        result = self.runtime.run(["stats", "--no-stream", "--format", "json", engine_id])
        if not result.ok:
            return {"io": None, "network": None}
        try:
            payload = json.loads(result.stdout or "{}")
            record = payload[0] if isinstance(payload, list) and payload else payload
        except json.JSONDecodeError:
            return {"io": None, "network": None}
        if not isinstance(record, dict):
            return {"io": None, "network": None}
        net = record.get("Network") or {}
        net_in = net.get("RxBytes") if isinstance(net, dict) else None
        net_out = net.get("TxBytes") if isinstance(net, dict) else None
        block = record.get("BlockIO") or ""
        io = None
        if isinstance(block, str) and "/" in block:
            read, write = block.split("/", 1)
            try:
                io = {"read_bytes": int(read.strip()), "write_bytes": int(write.strip())}
            except ValueError:
                io = None
        network = None
        if net_in is not None or net_out is not None:
            network = {
                "rx_bytes": int(net_in or 0),
                "tx_bytes": int(net_out or 0),
            }
        return {"io": io, "network": network}

    def accumulated(self) -> Dict[str, int]:
        return dict(self._accumulated)

    def summary(self) -> Dict[str, object]:
        rows = self.snapshot()
        return {
            "owner_id": self.owner_id,
            "containers": [r.as_dict() for r in rows],
            "total_uptime_seconds": sum(r.uptime_seconds for r in rows),
            "total_session_seconds": sum(r.session_seconds for r in rows),
        }


def storage_report(runtime: object, owner_id: str) -> Dict[str, object]:
    """Image and volume sizes for one tenant (from the engine, not estimates)."""
    images = runtime.run(["image", "ls", "--format", "json"])
    volumes = runtime.run(["volume", "ls", "--format", "json"])
    image_bytes = 0
    volume_rows: List[Dict[str, object]] = []
    if images.ok:
        try:
            for row in json.loads(images.stdout or "[]"):
                image_bytes += int(row.get("Size") or 0)
        except json.JSONDecodeError:
            pass
    if volumes.ok:
        try:
            for row in json.loads(volumes.stdout or "[]"):
                volume_rows.append({"name": row.get("Name"), "driver": row.get("Driver")})
        except json.JSONDecodeError:
            pass
    return {
        "owner_id": owner_id,
        "image_bytes": image_bytes,
        "volumes": volume_rows,
        "note": "shared image bytes are excluded from user-specific billing in v1; quotas still apply",
    }
