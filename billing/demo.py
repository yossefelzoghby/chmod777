#!/usr/bin/env python3
"""Standalone billing demo (no backend, no database server, no Podman needed).

Replays ``fixtures/sample_events.json`` into the tracker, ticks the billing
worker once per simulated minute, and prints the resulting wallets, usage and
ledger. Every number printed is computed by the engine; nothing is hard-coded.

    python3 -m billing.demo
    python3 -m billing.demo --ticks 180 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

if __package__ in (None, ""):  # allow `python3 billing/demo.py`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from billing.billing_worker import BillingWorker, RecordingNotifier, RecordingStopper
    from billing.event_consumer import EventConsumer
    from billing.pricing import MICROTOKENS_PER_CT, default_policy_store, format_ct
    from billing.storage_interface import SQLiteStorage, parse_timestamp
    from billing.usage_tracker import UsageTracker
    from billing.wallet import ROLE_ADMIN, Actor, WalletService
else:
    from .billing_worker import BillingWorker, RecordingNotifier, RecordingStopper
    from .event_consumer import EventConsumer
    from .pricing import MICROTOKENS_PER_CT, default_policy_store, format_ct
    from .storage_interface import SQLiteStorage, parse_timestamp
    from .usage_tracker import UsageTracker
    from .wallet import ROLE_ADMIN, Actor, WalletService

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_events(path: Path):
    payload = json.loads(path.read_text())
    return payload, list(payload["events"])


def run(events, start_at, end_at, tick_seconds=60, initial_ct="1000"):
    clock = {"now": start_at}
    storage = SQLiteStorage(":memory:")
    wallets = WalletService(storage, clock=lambda: clock["now"])
    owners = sorted({e["owner_id"] for e in events})
    for owner in owners:
        wallets.create_wallet(
            owner, initial_microtokens=int(Decimal(initial_ct) * MICROTOKENS_PER_CT)
        )
    tracker = UsageTracker(storage, policies=default_policy_store())
    consumer = EventConsumer(storage, tracker)
    notifier, stopper = RecordingNotifier(), RecordingStopper()
    worker = BillingWorker(
        storage, wallets, tracker, clock=lambda: clock["now"],
        notifier=notifier, stopper=stopper, tick_seconds=tick_seconds,
    )

    ordered = sorted(events, key=lambda e: e["occurred_at"])
    pending = list(ordered)
    results = []
    while clock["now"] <= end_at:
        while pending and parse_timestamp(pending[0]["occurred_at"]) <= clock["now"]:
            results.append(consumer.consume_dict(pending.pop(0)))
        clock["now"] = min(clock["now"] + timedelta(seconds=tick_seconds), end_at)
        worker.run_once()
        if clock["now"] >= end_at:
            break
    for event in pending:
        results.append(consumer.consume_dict(event))

    return {
        "owners": owners,
        "event_results": [r.as_dict() for r in results],
        "wallets": {o: wallets.get_balance(o).as_dict() for o in owners},
        "spending": {o: wallets.spending_summary(o) for o in owners},
        "usage": tracker.current_usage(clock["now"]),
        "reconciliation": {o: wallets.reconcile(o) for o in owners},
        "notifications": notifier.events,
        "stopped": stopper.stopped,
        "ledger": [
            {
                "entry_type": e.entry_type.value,
                "owner_id": e.owner_id,
                "amount_ct": format_ct(Decimal(e.amount_microtokens) / MICROTOKENS_PER_CT),
                "balance_after_ct": format_ct(
                    Decimal(e.balance_after_microtokens) / MICROTOKENS_PER_CT
                ),
                "resource_id": e.resource_id,
                "pricing_version": e.pricing_version,
            }
            for e in storage.list_ledger_entries()[-12:]
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Cloud Token billing demo")
    parser.add_argument("--fixture", default=str(FIXTURES / "sample_events.json"))
    parser.add_argument("--end", default=None, help="demo end timestamp (UTC ISO-8601)")
    parser.add_argument("--tick", type=int, default=60, help="tick length in seconds")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)

    payload, events = load_events(Path(args.fixture))
    start_at = min(parse_timestamp(e["occurred_at"]) for e in events)
    end_at = parse_timestamp(args.end or payload.get("now") or "2026-03-01T15:00:00+00:00")
    report = run(events, start_at, end_at, tick_seconds=args.tick)

    if args.json:
        print(json.dumps(report, indent=2, default=str))
        return 0

    print("Cloud Token billing demo (simulated credits, no real money)\n")
    print(f"events consumed: {len(report['event_results'])}")
    for result in report["event_results"]:
        print(f"  {result['event_id']:<24} {result['status']:<10} {result['detail']}")
    print("\nwallets:")
    for owner in report["owners"]:
        balance = report["wallets"][owner]
        spending = report["spending"][owner]
        print(
            f"  {owner:<10} balance {balance['balance_ct']:>10} CT"
            f"   charged {spending['charged_ct']:>8} CT"
            f"   arrears {spending['outstanding_arrears_ct']:>6} CT"
            f"   reconcile {'ok' if report['reconciliation'][owner]['ok'] else 'MISMATCH'}"
        )
        for resource, amount in spending["charge_by_resource"].items():
            print(f"      {resource:<12} {amount:>8} CT")
    print("\nresources:")
    for row in report["usage"]:
        print(
            f"  {row['resource_id']:<10} {row['resource_type']:<10} {row['state']:<8}"
            f" billable {row['accumulated_billable_seconds']:>6}s"
            f" + {row['current_segment_seconds']:>5}s"
            f"  uncertain intervals: {row['uncertain_intervals']}"
        )
    print("\nlast ledger entries:")
    for entry in report["ledger"]:
        print(
            f"  {entry['entry_type']:<11} {entry['owner_id']:<10}"
            f" {entry['amount_ct']:>10} CT -> {entry['balance_after_ct']:>10} CT"
            f" {entry['resource_id'] or '-'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
