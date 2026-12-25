# Test evidence - billing

Environment: development sandbox, Python 3.10.12, SQLite 3.37.2, no database
server. Command: `python3 -m unittest discover -s billing/tests -t .`

**64 tests, all passing (OK).** Run time ~0.29 s.

| Test module | Tests | Result |
| --- | --- | --- |
| `test_pricing.py` | 11 | OK |
| `test_wallet.py` | 17 | OK |
| `test_usage_tracker.py` | 15 | OK |
| `test_billing_worker.py` | 21 | OK |

## Expected vs actual

| # | Check | Expected | Actual | Result |
| --- | --- | --- | --- | --- |
| 1 | VM 4 vCPU / 8 GiB / 80 GiB hourly rate | 20 CT/h | 20 CT/h | PASS |
| 2 | Same VM for 3 hours | 60 CT charged, balance 940 CT | 60 CT, 940 CT | PASS |
| 3 | Container 2 CPU / 2 GiB / 10 GiB hourly rate | 3.2 CT/h | 3.2 CT/h | PASS |
| 4 | Container 1 hour | 3.2 CT | 3.2 CT | PASS |
| 5 | Stopped VM | storage only (4 CT/h) | 4 CT/h | PASS |
| 6 | Paused VM | compute + storage (20 CT/h) | 20 CT/h | PASS |
| 7 | Fractional hour (90 min of 20 CT/h) | 30 CT | 30 CT | PASS |
| 8 | Rounding rule (1 s of 1 CT/h) | 278 uCT | 278 uCT | PASS |
| 9 | Deleted resource | storage released (0 CT/h) | 0 CT/h | PASS |
| 10 | Minute-by-minute charging over 3 h | exactly 60 CT (carry keeps the fraction) | 60 CT | PASS |
| 11 | Single 17 s tick of 20 CT/h | 0.094444 CT | 0.094444 CT | PASS |
| 12 | Two resources billed independently | VM 20 CT + container 3.2 CT | 20 / 3.2 | PASS |
| 13 | Initial grant | 1000 CT, once | 1000 CT, one grant entry | PASS |
| 14 | Repeated `create_wallet` | no second grant | one grant entry | PASS |
| 15 | User adds credits | `AuthorizationError` | `AuthorizationError` | PASS |
| 16 | Admin adds credits | balance 1050 CT | 1050 CT | PASS |
| 17 | Admin debits as worker | `AuthorizationError` | `AuthorizationError` | PASS |
| 18 | User debits wallet | `AuthorizationError` | `AuthorizationError` | PASS |
| 19 | Adjustment without a reason | `WalletError` | `WalletError` | PASS |
| 20 | Frozen wallet blocks charges | `WalletFrozen` | `WalletFrozen` | PASS |
| 21 | Charge larger than the balance | `InsufficientCredit`, balance unchanged | same | PASS |
| 22 | Same charge key three times | charged once | one entry | PASS |
| 23 | Duplicate ledger entry | rejected | rejected | PASS |
| 24 | Tampered balance | reconcile reports the difference | difference 1 uCT | PASS |
| 25 | Transaction rollback on crash | balance and ledger unchanged | unchanged | PASS |
| 26 | SQLite and in-memory parity for the same flow | same balance, reconcile ok | same | PASS |
| 27 | Spending summary splits charges and arrears | charged 12.5 CT, arrears 3 CT | same | PASS |
| 28 | Run -> stop interval split | `[running 7200 s, stopped 3600 s]` | same | PASS |
| 29 | Pause/resume split | `[running 3600, paused 3600, running 3600]` | same | PASS |
| 30 | Reconfigure splits on allocation change | 2 intervals, cpu 2 -> 4 | same | PASS |
| 31 | Delete releases storage | single running interval only | same | PASS |
| 32 | Storage continues after stop | 9 h stopped interval | 9 h | PASS |
| 33 | Price version change splits the interval | `v1` 3600 s + `v2` 3600 s | same | PASS |
| 34 | Commit advances the segment | 60 s + 60 s | same | PASS |
| 35 | Replayed event | `duplicate`, billed once | same | PASS |
| 36 | Event without `occurred_at` | `rejected`, no invented time | `rejected` | PASS |
| 37 | Out-of-order event | applied, flagged `out-of-order event` | same | PASS |
| 38 | Cursor records last sequence/event id | seq 2, `e2` | same | PASS |
| 39 | Terminal session is free | 0 intervals, `billable=False` | same | PASS |
| 40 | Unknown session kind | `ValueError` | `ValueError` | PASS |
| 41 | Podman action mapping (`pause`, `remove`) | running->paused, stopped->deleted | same | PASS |
| 42 | Repeated tick at the same instant | no extra charge | no extra charge | PASS |
| 43 | Worker restart on the same durable store | no recharge | no recharge | PASS |
| 44 | Duplicate event id then more ticks | only the new interval charged | same | PASS |
| 45 | Wallet 10 CT, 2 h of 20 CT/h | balance 0, arrears 30 CT, reconcile ok | same | PASS |
| 46 | Depletion | graceful stop requested, sessions revoked, notification | same | PASS |
| 47 | Failed graceful stop | escalated, recorded in the report | same | PASS |
| 48 | Admission with 5 CT for a 20 CT/h VM | rejected, `insufficient_credit` | same | PASS |
| 49 | Admission with 1000 CT | admitted, 3,200,000 uCT reserved | same | PASS |
| 50 | Depleted account | new compute blocked until settled | blocked, then admitted after top-up | PASS |
| 51 | Low balance | notification emitted | emitted | PASS |
| 52 | Price change mid-run | 20 CT + 28 CT = 48 CT, both versions recorded | same | PASS |
| 53 | Historical entries after more ticks | first five entries unchanged | unchanged | PASS |
| 54 | Two workers on one wallet | no overdraw, reconcile ok | same | PASS |
| 55 | 240 ticks, two resources | wallet and ledger consistent | difference 0 uCT | PASS |

## Demo output (real engine output, reproducible)

`python3 -m billing.demo` over `fixtures/sample_events.json` (07 events, one
deliberate replay):

```
tenant-a   balance      933.4 CT   charged     66.6 CT   arrears      0 CT   reconcile ok
    vm-a-1             60 CT      (1 h running at 20 CT/h + 2 h paused at 20 CT/h)
    ct-a-1            6.6 CT      (2 h running at 3.2 CT/h + 1 h stopped at 0.2 CT/h)
tenant-b   balance      995.2 CT   charged      4.8 CT   arrears      0 CT   reconcile ok
    ct-b-1            4.8 CT      (3 h at 1.6 CT/h)
```

## Not covered here

| Item | Status | Why |
| --- | --- | --- |
| PostgreSQL row-lock concurrency (`SELECT ... FOR UPDATE`) | NOT RUN | No database server in this environment; the adapter contract documents where the lock goes and Member 5 owns the migration |
| Multi-process worker race on a shared database | NOT RUN | Needs PostgreSQL |
| Production load / throughput numbers | NOT RUN | No numbers invented |
| Byte-level storage accounting and deduplication | Out of scope for v1 | The brief specifies allocation-based charging |
| Dunning/collection flow for arrears | Not implemented | Arrears are recorded and summarised only |
