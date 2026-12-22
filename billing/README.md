# billing - Cloud Token virtual billing engine (Member 4)

Simulated credits for VMs and containers. **Cloud Tokens are not money, payment,
crypto or an authentication token**, and nothing here moves real funds.

Independent of the backend: it consumes normalized usage events, prices them with
a frozen versioned policy, and writes immutable ledger entries against integer
microtoken wallets. SQLite and in-memory adapters are included; Member 5 owns the
production PostgreSQL migrations.

## Modules

| Module | Responsibility |
| --- | --- |
| `pricing.py` | Versioned rates, `Decimal`/integer-microtoken money, the documented rounding rule, worked examples, price-version store |
| `wallet.py` | Wallet creation with the one-time 1000 CT grant, balance, admin credits, worker debits, audited refunds/adjustments, estimates, history, spending summary, reconciliation |
| `ledger.py` | Append-only entries, unique idempotency keys, balance replay, invariant checks |
| `storage_interface.py` | Storage adapter protocol, `InMemoryStorage`, `SQLiteStorage` (`BEGIN IMMEDIATE`, unique keys), transactions |
| `usage_tracker.py` | Usage events to billable intervals: split on state, allocation and price-version change, dedupe metadata, uncertain-interval flagging, free terminal sessions |
| `event_consumer.py` | Durable event consumption with `event_id` deduplication and per-resource cursors |
| `billing_worker.py` | ~60 s ticks on real elapsed time, idempotent charges, atomic charge+cursor commit, admission, low-balance and depletion handling, arrears |

Supporting files: `tests/` (64 tests), `fixtures/sample_events.json`,
`fixtures/pricing_policy_v1.json`, `demo.py`, `README.md`, `TEST_EVIDENCE.md`.

## Pricing v1

| Resource | Compute (running **or paused**) | Storage (until released) |
| --- | --- | --- |
| VM | 2 CT/vCPU/hour + 1 CT/GiB RAM/hour | 0.05 CT/GiB allocated disk/hour |
| Container | 1 CT/allocated CPU/hour + 0.5 CT/GiB RAM/hour | 0.02 CT/GiB persistent storage/hour |

Stopped resources bill storage only. Paused resources keep the compute
reservation. `Charge = rate x billable seconds / 3600`.

Money handling: 1 CT = 1,000,000 microtokens, integer arithmetic in the wallet,
`Decimal` rates, and a sub-microtoken remainder carried per resource so a
minute-by-minute charge total equals the exact rounded charge for the period
(3 hours of a 4 vCPU / 8 GiB / 80 GiB VM is exactly 60 CT, not 59.99994).

## Example

```bash
python3 -m billing.demo
```

```
wallets:
  tenant-a   balance      933.4 CT   charged     66.6 CT   arrears      0 CT   reconcile ok
      vm-a-1             60 CT
      ct-a-1            6.6 CT
  tenant-b   balance      995.2 CT   charged      4.8 CT   arrears      0 CT   reconcile ok
      ct-b-1            4.8 CT
```

`tenant-a`'s VM runs one hour at 20 CT/h, is paused for two hours (still 20 CT/h)
and its container runs two hours at 3.2 CT/h then sits stopped for one hour at
0.2 CT/h of storage. All of those numbers come from the engine, not from the demo.

Programmatic use:

```python
from decimal import Decimal
from billing.storage_interface import SQLiteStorage
from billing.wallet import WalletService, Actor, ROLE_ADMIN
from billing.usage_tracker import UsageTracker, UsageEvent
from billing.event_consumer import EventConsumer
from billing.billing_worker import BillingWorker

storage = SQLiteStorage("/var/lib/chmod777/billing.db")
wallets = WalletService(storage)
wallets.create_wallet("tenant-a")                      # 1000 CT, granted once

tracker = UsageTracker(storage)
consumer = EventConsumer(storage, tracker)
consumer.consume_dict({                                # from container_monitor
    "event_id": "pev-1", "owner_id": "tenant-a", "resource_id": "ct-1",
    "resource_type": "container", "event_type": "start",
    "occurred_at": "2026-03-01T12:00:00+00:00", "state_before": None,
    "state_after": "running", "allocation": {"cpu": "2", "ram_mib": 2048, "disk_gib": 10},
    "sequence": 1,
})

worker = BillingWorker(storage, wallets, tracker)
worker.run_once()                                      # charges elapsed intervals
print(wallets.get_balance("tenant-a").as_dict())
```

## Invariants the tests check

* 1000 CT granted exactly once, even if wallet creation is called repeatedly.
* No floating-point wallet arithmetic; balance is integer microtokens.
* Users cannot add credits or debit a wallet; the worker cannot adjust balances;
  admin credits, refunds and adjustments are audited.
* No negative balances. When the balance runs out the worker charges what is
  available, records the remainder as **arrears** on the ledger entry, notifies,
  asks for a graceful stop, revokes sessions, and blocks new compute starts. It
  never deletes disks and never rounds an outstanding charge to zero.
* Idempotency: the same charge key, the same `event_id`, or a repeated tick at the
  same instant never double-charges; a restarted worker resumes from the cursor.
* Historical charges are immutable; a price change splits intervals and stamps
  each with its own pricing version.
* Wallet and ledger reconcile after every scenario.

## Limitations

* Concurrency is proven on SQLite (write lock) and the in-memory adapter
  (compare-and-set on wallet version). **Real PostgreSQL row-lock concurrency is
  not tested here** - the brief requires it before release, and the adapter
  contract documents where `SELECT ... FOR UPDATE` belongs.
* The worker charges on a tick; the interval it bills is the elapsed time since
  the last tick, so a long outage is billed as one interval with the correct
  total, but the ledger granularity is coarser than 60 s after a restart.
* Arrears are recorded per charge entry and summarised; there is no separate
  dunning/collection flow.
* Storage byte-level accounting (per-image deduplication, volume shrink) is out of
  scope for v1; allocation-based charging is what the brief specifies.
