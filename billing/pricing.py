"""Versioned Cloud Token (CT) pricing policy.

Cloud Tokens are simulated credits. They are not currency, payment, crypto or
authentication tokens, and nothing in this module moves real money.

Money representation
--------------------
* 1 CT == 1_000_000 microtokens (uCT). Wallets store integer microtokens only.
* Rates are Decimal, never float.
* Rounding rule (documented, applied at charge time): a charge is computed as
  ``rate_ct_per_hour * billable_seconds / 3600`` and rounded HALF-UP to the
  nearest whole microtoken when the ledger entry is written. Rounding happens
  once per ledger entry, never per sub-component, so a split interval cannot
  accumulate drift beyond one microtoken per entry.

Pricing v1 (from the task brief)
--------------------------------
VM:        2 CT/vCPU/hour + 1 CT/GiB RAM/hour (running or paused)
           + 0.05 CT/GiB allocated disk/hour until released
Container: 1 CT/allocated CPU/hour + 0.5 CT/GiB RAM/hour (running or paused)
           + 0.02 CT/GiB allocated persistent storage/hour until released
Stopped resources incur storage only. Paused resources keep the compute
reservation and are charged for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Iterable, Mapping, Optional

MICROTOKENS_PER_CT = 1_000_000
_MICRO = Decimal(MICROTOKENS_PER_CT)
SECONDS_PER_HOUR = Decimal(3600)

STATE_CREATING = "creating"
STATE_STOPPED = "stopped"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"
STATE_STOPPING = "stopping"
STATE_FAILED = "failed"
STATE_DELETING = "deleting"
STATE_DELETED = "deleted"

RESOURCE_VM = "vm"
RESOURCE_CONTAINER = "container"

#: States that keep the compute reservation (charged CPU + RAM).
COMPUTE_STATES = frozenset({STATE_RUNNING, STATE_PAUSED})
#: States where the resource no longer exists, so allocated storage is released.
RELEASED_STATES = frozenset({STATE_DELETED})

GIB_IN_MIB = Decimal(1024)


def format_ct(value: Decimal) -> str:
    """Plain decimal string for CT amounts (no exponent, no trailing zeros)."""
    text = format(Decimal(value).normalize(), "f")
    return "0" if text in ("-0", "") else text


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ResourceAllocation:
    """Allocation snapshot for one billable interval."""

    cpu: Decimal
    ram_mib: int
    disk_gib: int

    def __post_init__(self) -> None:
        if not isinstance(self.cpu, Decimal):
            object.__setattr__(self, "cpu", Decimal(str(self.cpu)))
        if self.cpu < 0 or self.ram_mib < 0 or self.disk_gib < 0:
            raise ValueError("allocation values must be non-negative")

    @property
    def ram_gib(self) -> Decimal:
        return Decimal(self.ram_mib) / GIB_IN_MIB

    def as_dict(self) -> Dict[str, str]:
        return {
            "cpu": str(self.cpu),
            "ram_mib": str(self.ram_mib),
            "disk_gib": str(self.disk_gib),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "ResourceAllocation":
        return cls(
            cpu=Decimal(str(data.get("cpu", "0"))),
            ram_mib=int(data.get("ram_mib", 0)),  # type: ignore[arg-type]
            disk_gib=int(data.get("disk_gib", 0)),  # type: ignore[arg-type]
        )


@dataclass(frozen=True)
class ResourceRates:
    """Per-hour rates for one resource type, in CT."""

    resource_type: str
    cpu_ct_per_hour: Decimal
    ram_ct_per_gib_hour: Decimal
    storage_ct_per_gib_hour: Decimal
    paused_charges_compute: bool = True

    def compute_ct_per_hour(self, allocation: ResourceAllocation) -> Decimal:
        return (
            allocation.cpu * self.cpu_ct_per_hour
            + allocation.ram_gib * self.ram_ct_per_gib_hour
        )

    def storage_ct_per_hour(self, allocation: ResourceAllocation) -> Decimal:
        return Decimal(allocation.disk_gib) * self.storage_ct_per_gib_hour


@dataclass(frozen=True)
class PricingPolicy:
    """A frozen, versioned price list.

    A policy is never edited in place: a price change creates a new version with
    a later ``effective_from``. Every billed interval records the version that
    priced it, so historical charges are never rewritten.
    """

    version: str
    effective_from: datetime
    rates: Mapping[str, ResourceRates]
    rounding: str = "half_up_to_microtoken"
    notes: str = ""

    def rates_for(self, resource_type: str) -> ResourceRates:
        try:
            return self.rates[resource_type]
        except KeyError as exc:
            raise KeyError(f"no rates for resource type {resource_type!r}") from exc

    def hourly_rate_ct(
        self,
        resource_type: str,
        allocation: ResourceAllocation,
        state: str,
    ) -> Decimal:
        """Total CT/hour for a resource in ``state`` with ``allocation``."""
        rates = self.rates_for(resource_type)
        total = Decimal(0)
        if state in COMPUTE_STATES:
            if state == STATE_PAUSED and not rates.paused_charges_compute:
                pass
            else:
                total += rates.compute_ct_per_hour(allocation)
        if state not in RELEASED_STATES:
            total += rates.storage_ct_per_hour(allocation)
        return total

    def charge_microtokens(
        self,
        resource_type: str,
        allocation: ResourceAllocation,
        state: str,
        billable_seconds: Decimal,
    ) -> int:
        """Charge in integer microtokens for one interval."""
        if billable_seconds < 0:
            raise ValueError("billable_seconds must be non-negative")
        rate = self.hourly_rate_ct(resource_type, allocation, state)
        ct = rate * Decimal(billable_seconds) / SECONDS_PER_HOUR
        return int((ct * _MICRO).quantize(Decimal(1), rounding=ROUND_HALF_UP))

    def estimate_ct(
        self,
        resource_type: str,
        allocation: ResourceAllocation,
        state: str,
        billable_seconds: Decimal,
    ) -> Decimal:
        """Human-facing estimate in CT (never used for ledger arithmetic)."""
        rate = self.hourly_rate_ct(resource_type, allocation, state)
        return (rate * Decimal(billable_seconds) / SECONDS_PER_HOUR).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )


def v1_rates() -> Dict[str, ResourceRates]:
    return {
        RESOURCE_VM: ResourceRates(
            resource_type=RESOURCE_VM,
            cpu_ct_per_hour=Decimal("2"),
            ram_ct_per_gib_hour=Decimal("1"),
            storage_ct_per_gib_hour=Decimal("0.05"),
            paused_charges_compute=True,
        ),
        RESOURCE_CONTAINER: ResourceRates(
            resource_type=RESOURCE_CONTAINER,
            cpu_ct_per_hour=Decimal("1"),
            ram_ct_per_gib_hour=Decimal("0.5"),
            storage_ct_per_gib_hour=Decimal("0.02"),
            paused_charges_compute=True,
        ),
    }


def make_v1_policy(
    version: str = "v1",
    effective_from: Optional[datetime] = None,
) -> PricingPolicy:
    return PricingPolicy(
        version=version,
        effective_from=effective_from or datetime(2026, 1, 1, tzinfo=timezone.utc),
        rates=v1_rates(),
        notes=(
            "Task 4 pricing v1: VM 2/1/0.05 CT per vCPU/GiB RAM/GiB disk hour, "
            "container 1/0.5/0.02 CT per CPU/GiB RAM/GiB storage hour."
        ),
    )


class PricingPolicyStore:
    """Immutable set of policy versions, resolvable by version or by time."""

    def __init__(self, policies: Iterable[PricingPolicy] = ()) -> None:
        self._by_version: Dict[str, PricingPolicy] = {}
        for policy in policies:
            self.add(policy)

    def add(self, policy: PricingPolicy) -> None:
        if policy.version in self._by_version:
            existing = self._by_version[policy.version]
            if existing != policy:
                raise ValueError(
                    f"pricing version {policy.version!r} is frozen and cannot change"
                )
            return
        self._by_version[policy.version] = policy

    def get(self, version: str) -> PricingPolicy:
        try:
            return self._by_version[version]
        except KeyError as exc:
            raise KeyError(f"unknown pricing version {version!r}") from exc

    def versions(self):
        return sorted(self._by_version)

    def for_time(self, moment: datetime) -> PricingPolicy:
        """Newest policy whose effective_from is at or before ``moment``."""
        eligible = [p for p in self._by_version.values() if p.effective_from <= moment]
        if not eligible:
            raise KeyError(f"no pricing policy effective at {moment.isoformat()}")
        return max(eligible, key=lambda p: p.effective_from)

    def current(self, now: Optional[datetime] = None) -> PricingPolicy:
        return self.for_time(now or utcnow())


def default_policy_store() -> PricingPolicyStore:
    store = PricingPolicyStore()
    store.add(make_v1_policy())
    return store
