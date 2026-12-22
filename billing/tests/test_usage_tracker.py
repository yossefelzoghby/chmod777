"""Tests: usage event tracking, interval splitting, dedup, uncertain intervals."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from billing.event_consumer import EventConsumer  # noqa: E402
from billing.pricing import ResourceAllocation, make_v1_policy  # noqa: E402
from billing.storage_interface import InMemoryStorage  # noqa: E402
from billing.usage_tracker import UsageEvent, UsageTracker, event_from_podman  # noqa: E402

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
VM = ResourceAllocation(cpu=Decimal(4), ram_mib=8192, disk_gib=80)
CONTAINER = ResourceAllocation(cpu=Decimal(2), ram_mib=2048, disk_gib=10)


def event(event_id, kind, at, before, after, alloc=CONTAINER, rid="ct1", owner="A", seq=None, uncertain=False, rtype="container"):
    return UsageEvent(
        event_id=event_id,
        owner_id=owner,
        resource_id=rid,
        resource_type=rtype,
        event_type=kind,
        occurred_at=at,
        state_before=before,
        state_after=after,
        allocation=alloc,
        sequence=seq,
        uncertain=uncertain,
    )


class IntervalTests(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryStorage()
        self.tracker = UsageTracker(self.storage)
        self.consumer = EventConsumer(self.storage, self.tracker)

    def test_run_then_stop_splits_intervals(self):
        self.consumer.consume(event("e1", "start", T0, None, "running"))
        self.consumer.consume(event("e2", "stop", T0 + timedelta(hours=2), "running", "stopped"))
        intervals = self.tracker.collect_billable(T0 + timedelta(hours=3))
        states = [(i.state, i.seconds) for i in intervals]
        self.assertEqual(states, [("running", 7200), ("stopped", 3600)])

    def test_pause_and_resume_split(self):
        self.consumer.consume(event("e1", "start", T0, None, "running"))
        self.consumer.consume(event("e2", "pause", T0 + timedelta(hours=1), "running", "paused"))
        self.consumer.consume(event("e3", "resume", T0 + timedelta(hours=2), "paused", "running"))
        intervals = self.tracker.collect_billable(T0 + timedelta(hours=3))
        self.assertEqual(
            [(i.state, i.seconds) for i in intervals],
            [("running", 3600), ("paused", 3600), ("running", 3600)],
        )

    def test_reconfigure_splits_on_allocation_change(self):
        self.consumer.consume(event("e1", "start", T0, None, "running", alloc=CONTAINER))
        bigger = ResourceAllocation(cpu=Decimal(4), ram_mib=4096, disk_gib=10)
        self.consumer.consume(
            event("e2", "reconfigure", T0 + timedelta(hours=1), "running", "running", alloc=bigger)
        )
        intervals = self.tracker.collect_billable(T0 + timedelta(hours=2))
        self.assertEqual(len(intervals), 2)
        self.assertEqual(intervals[0].allocation.cpu, Decimal(2))
        self.assertEqual(intervals[1].allocation.cpu, Decimal(4))

    def test_delete_releases_storage(self):
        self.consumer.consume(event("e1", "start", T0, None, "running"))
        self.consumer.consume(event("e2", "delete", T0 + timedelta(hours=1), "running", "deleted"))
        intervals = self.tracker.collect_billable(T0 + timedelta(hours=5))
        self.assertEqual([(i.state, i.seconds) for i in intervals], [("running", 3600)])
        self.assertEqual(intervals[0].pricing_version, "v1")

    def test_storage_continues_after_stop(self):
        self.consumer.consume(event("e1", "start", T0, None, "running"))
        self.consumer.consume(event("e2", "stop", T0 + timedelta(hours=1), "running", "stopped"))
        intervals = self.tracker.collect_billable(T0 + timedelta(hours=10))
        stopped = [i for i in intervals if i.state == "stopped"]
        self.assertEqual(stopped[0].seconds, 9 * 3600)

    def test_price_version_change_splits_interval(self):
        from billing.pricing import PricingPolicyStore

        store = PricingPolicyStore()
        store.add(make_v1_policy())
        store.add(make_v1_policy(version="v2", effective_from=T0 + timedelta(hours=1)))
        tracker = UsageTracker(InMemoryStorage(), policies=store)
        consumer = EventConsumer(tracker.storage, tracker)
        consumer.consume(event("e1", "start", T0, None, "running"))
        intervals = tracker.collect_billable(T0 + timedelta(hours=2))
        self.assertEqual(
            [(i.pricing_version, i.seconds) for i in intervals],
            [("v1", 3600), ("v2", 3600)],
        )

    def test_commit_billed_advances_segment(self):
        self.consumer.consume(event("e1", "start", T0, None, "running"))
        first = self.tracker.collect_billable(T0 + timedelta(minutes=1))
        self.tracker.commit_billed(T0 + timedelta(minutes=1), {"ct1"})
        second = self.tracker.collect_billable(T0 + timedelta(minutes=2))
        self.assertEqual(first[0].seconds, 60)
        self.assertEqual(second[0].seconds, 60)
        self.assertEqual(second[0].start, T0 + timedelta(minutes=1))


class DedupTests(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryStorage()
        self.tracker = UsageTracker(self.storage)
        self.consumer = EventConsumer(self.storage, self.tracker)

    def test_replayed_event_is_not_counted_twice(self):
        e = event("e1", "start", T0, None, "running")
        self.assertEqual(self.consumer.consume(e).status, "applied")
        self.assertEqual(self.consumer.consume(e).status, "duplicate")
        intervals = self.tracker.collect_billable(T0 + timedelta(hours=1))
        self.assertEqual(len(intervals), 1)

    def test_event_without_timestamp_is_rejected(self):
        result = self.consumer.consume_dict(
            {
                "event_id": "e9",
                "owner_id": "A",
                "resource_id": "ct1",
                "event_type": "start",
                "state_after": "running",
                "allocation": {"cpu": "1", "ram_mib": 512, "disk_gib": 1},
            }
        )
        self.assertEqual(result.status, "rejected")
        self.assertIn("occurred_at", result.detail)

    def test_out_of_order_event_is_flagged_not_rebilled(self):
        self.consumer.consume(event("e1", "start", T0, None, "running"))
        self.consumer.consume(event("e2", "pause", T0 + timedelta(hours=2), "running", "paused"))
        result = self.consumer.consume(
            event("e3", "resume", T0 + timedelta(hours=1), "paused", "running")
        )
        self.assertEqual(result.status, "applied")
        state = self.tracker.storage.load_usage_state("ct1")
        self.assertEqual(state["anomalies"][0]["reason"], "out-of-order event")

    def test_cursor_tracks_last_sequence(self):
        self.consumer.consume(event("e1", "start", T0, None, "running", seq=1))
        self.consumer.consume(event("e2", "stop", T0 + timedelta(minutes=5), "running", "stopped", seq=2))
        cursor = self.consumer.cursor_for("ct1")
        self.assertEqual(cursor["last_sequence"], 2)
        self.assertEqual(cursor["last_event_id"], "e2")


class SessionTests(unittest.TestCase):
    def test_terminal_session_is_free(self):
        storage = InMemoryStorage()
        tracker = UsageTracker(storage)
        tracker.record_session("A", "ct1", "container-terminal", T0, T0 + timedelta(hours=2))
        sessions = tracker.sessions()
        self.assertEqual(len(sessions), 1)
        self.assertFalse(sessions[0]["billable"])
        # No usage state is created by a session, so no compute time is billed.
        self.assertEqual(tracker.collect_billable(T0 + timedelta(hours=3)), [])

    def test_unknown_session_kind_rejected(self):
        with self.assertRaises(ValueError):
            UsageTracker(InMemoryStorage()).record_session("A", "ct1", "telnet", T0)


class PodmanMappingTests(unittest.TestCase):
    def test_podman_actions_map_to_usage_events(self):
        e = event_from_podman(
            owner_id="A",
            resource_id="ct1",
            action="pause",
            occurred_at=T0,
            allocation=CONTAINER,
        )
        self.assertEqual((e.state_before, e.state_after), ("running", "paused"))
        removed = event_from_podman(
            owner_id="A",
            resource_id="ct1",
            action="remove",
            occurred_at=T0,
            allocation=CONTAINER,
        )
        self.assertEqual(removed.state_after, "deleted")

    def test_unsupported_action_rejected(self):
        with self.assertRaises(ValueError):
            event_from_podman(
                owner_id="A",
                resource_id="ct1",
                action="exec",
                occurred_at=T0,
                allocation=CONTAINER,
            )


if __name__ == "__main__":
    unittest.main()
