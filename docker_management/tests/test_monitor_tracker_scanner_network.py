"""Tests: event monitoring, reconciliation, runtime accounting, scanning."""

import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from docker_management.container_monitor import ContainerMonitorAdapter  # noqa: E402
from docker_management.image_scanner import (  # noqa: E402
    ScanPolicy,
    ScanReport,
    TrivyScanner,
    rescan_required,
)
from docker_management.network_adapter import (  # noqa: E402
    GatewayPublisher,
    NetworkAdapter,
)
from docker_management.runtime_interface import (  # noqa: E402
    Allocation,
    CommandResult,
    PolicyViolation,
    PortMapping,
    ValidationError,
)
from docker_management.runtime_tracker import RuntimeTracker, storage_report  # noqa: E402

OWNER = "tenant-a"
NOW = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
ALLOC = Allocation(cpu=1, ram_mib=512, disk_gib=5)


class FakeMonitorRuntime:
    def __init__(self, events=None, rows=None):
        self.events = events or []
        self.rows = rows or []
        self.calls = []

    def run(self, args, timeout=None):
        args = [str(a) for a in args]
        self.calls.append(tuple(args))
        if args[0] == "events":
            return CommandResult(tuple(args), 0, "\n".join(json.dumps(e) for e in self.events), "", 0.01)
        if args[0] == "ps":
            return CommandResult(tuple(args), 0, json.dumps(self.rows), "", 0.01)
        if args[0] == "inspect":
            return CommandResult(
                tuple(args),
                0,
                json.dumps([{"HostConfig": {"NanoCpus": 500_000_000, "Memory": 536870912}}]),
                "",
                0.01,
            )
        if args[0] == "stats":
            return CommandResult(
                tuple(args),
                0,
                json.dumps([{"BlockIO": "1024 / 2048", "Network": {"RxBytes": 10, "TxBytes": 20}}]),
                "",
                0.01,
            )
        if args[:2] == ["image", "ls"]:
            return CommandResult(tuple(args), 0, json.dumps([{"Size": 1000}]), "", 0.01)
        if args[:2] == ["volume", "ls"]:
            return CommandResult(tuple(args), 0, json.dumps([{"Name": "vol1", "Driver": "local"}]), "", 0.01)
        return CommandResult(tuple(args), 0, "", "", 0.01)


def podman_event(action, platform_id="pid-1", owner=OWNER, time="2026-03-01T12:00:00+00:00"):
    return {
        "Action": action,
        "time": time,
        "id": "engine-1",
        "Actor": {
            "Attributes": {
                "chmod777.owner": owner,
                "chmod777.platform_id": platform_id,
            }
        },
    }


class MonitorTests(unittest.TestCase):
    def test_events_map_to_usage_events(self):
        runtime = FakeMonitorRuntime(events=[podman_event("start"), podman_event("pause")])
        monitor = ContainerMonitorAdapter(runtime, OWNER, OWNER, default_allocation=ALLOC)
        events = monitor.poll_events()
        self.assertEqual([e["event_type"] for e in events], ["start", "pause"])
        self.assertEqual(events[0]["state_after"], "running")
        self.assertEqual(events[0]["resource_type"], "container")
        self.assertFalse(events[0]["uncertain"])
        self.assertEqual(events[0]["allocation"]["ram_mib"], "512")

    def test_other_tenant_events_are_dropped(self):
        runtime = FakeMonitorRuntime(
            events=[podman_event("start", platform_id="pid-9", owner="tenant-b")]
        )
        monitor = ContainerMonitorAdapter(runtime, OWNER, OWNER)
        self.assertEqual(monitor.poll_events(), [])

    def test_unknown_actions_are_ignored(self):
        runtime = FakeMonitorRuntime(events=[podman_event("exec")])
        monitor = ContainerMonitorAdapter(runtime, OWNER, OWNER)
        self.assertEqual(monitor.poll_events(), [])

    def test_reconcile_marks_state_drift_uncertain(self):
        rows = [
            {
                "Id": "engine-1",
                "Names": "cm-1",
                "State": "exited",
                "Labels": {"chmod777.owner": OWNER, "chmod777.platform_id": "pid-1"},
                "StartedAt": "2026-03-01T11:00:00+00:00",
            }
        ]
        runtime = FakeMonitorRuntime(rows=rows)
        monitor = ContainerMonitorAdapter(runtime, OWNER, OWNER)
        events = monitor.reconcile(known_states={"pid-1": "running"}, now=NOW)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "stop")
        self.assertTrue(events[0]["uncertain"])
        self.assertEqual(events[0]["source"], "reconcile")

    def test_reconcile_without_drift_emits_nothing(self):
        rows = [
            {
                "Id": "engine-1",
                "State": "running",
                "Labels": {"chmod777.owner": OWNER, "chmod777.platform_id": "pid-1"},
            }
        ]
        monitor = ContainerMonitorAdapter(FakeMonitorRuntime(rows=rows), OWNER, OWNER)
        self.assertEqual(monitor.reconcile(known_states={"pid-1": "running"}), [])

    def test_snapshot_skips_other_tenants(self):
        rows = [
            {"Id": "e1", "State": "running", "Labels": {"chmod777.owner": OWNER, "chmod777.platform_id": "p1"}},
            {"Id": "e2", "State": "running", "Labels": {"chmod777.owner": "tenant-b", "chmod777.platform_id": "p2"}},
        ]
        monitor = ContainerMonitorAdapter(FakeMonitorRuntime(rows=rows), OWNER, OWNER)
        self.assertEqual([c.platform_id for c in monitor.snapshot()], ["p1"])


class RuntimeTrackerTests(unittest.TestCase):
    def test_uptime_limits_and_counters(self):
        rows = [
            {
                "Id": "engine-1",
                "State": "running",
                "Labels": {"chmod777.owner": OWNER, "chmod777.platform_id": "p1"},
                "StartedAt": "2026-03-01T11:00:00+00:00",
            }
        ]
        tracker = RuntimeTracker(FakeMonitorRuntime(rows=rows), OWNER)
        snapshot = tracker.snapshot(now=NOW)
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0].uptime_seconds, 3600)
        self.assertEqual(snapshot[0].cpu_limit, 0.5)
        self.assertEqual(snapshot[0].ram_limit_mib, 512)
        self.assertEqual(snapshot[0].io_counters, {"read_bytes": 1024, "write_bytes": 2048})
        self.assertEqual(snapshot[0].network_counters, {"rx_bytes": 10, "tx_bytes": 20})

    def test_terminal_sessions_are_not_compute_runtime(self):
        rows = [
            {
                "Id": "engine-1",
                "State": "running",
                "Labels": {"chmod777.owner": OWNER, "chmod777.platform_id": "p1"},
                "StartedAt": "2026-03-01T11:00:00+00:00",
            }
        ]
        tracker = RuntimeTracker(FakeMonitorRuntime(rows=rows), OWNER)
        tracker.record_session("p1", 600)
        snapshot = tracker.snapshot(now=NOW)
        self.assertEqual(snapshot[0].uptime_seconds, 3600)
        self.assertEqual(snapshot[0].session_seconds, 600)

    def test_storage_report(self):
        report = storage_report(FakeMonitorRuntime(), OWNER)
        self.assertEqual(report["image_bytes"], 1000)
        self.assertEqual(report["volumes"][0]["name"], "vol1")


class NetworkTests(unittest.TestCase):
    def test_internal_network_is_created(self):
        adapter = NetworkAdapter(FakeMonitorRuntime(), OWNER, OWNER)
        result = adapter.ensure_tenant_network()
        self.assertTrue(result["created"])
        calls = [c for c in adapter.runtime.calls if c[0] == "network"]
        self.assertTrue(any("--internal" in call for call in calls), calls)

    def test_ports_require_gateway(self):
        adapter = NetworkAdapter(FakeMonitorRuntime(), OWNER, OWNER)
        with self.assertRaises(PolicyViolation):
            adapter.approve_ports([PortMapping(container_port=80, host_port=20001)])

    def test_gateway_approves_only_in_range_and_binds_localhost(self):
        gateway = GatewayPublisher()
        adapter = NetworkAdapter(FakeMonitorRuntime(), OWNER, OWNER, gateway=gateway)
        bindings = adapter.approve_ports([PortMapping(container_port=80, host_port=20001)])
        self.assertEqual(bindings[0], "127.0.0.1:20001:80/tcp")
        with self.assertRaises(PolicyViolation):
            adapter.approve_ports([PortMapping(container_port=80, host_port=80)])

    def test_gateway_refuses_port_taken_by_another_tenant(self):
        gateway = GatewayPublisher()
        first = NetworkAdapter(FakeMonitorRuntime(), "tenant-a", "tenant-a", gateway=gateway)
        first.approve_ports([PortMapping(container_port=80, host_port=20005)])
        second = NetworkAdapter(FakeMonitorRuntime(), "tenant-b", "tenant-b", gateway=gateway)
        with self.assertRaises(PolicyViolation):
            second.approve_ports([PortMapping(container_port=80, host_port=20005)])

    def test_egress_policy_is_recorded_as_intent(self):
        adapter = NetworkAdapter(FakeMonitorRuntime(), OWNER, OWNER)
        rule = adapter.set_egress_policy(["pypi.org"], [443])
        self.assertEqual(rule["status"], "pending")
        self.assertIn("Member 3", rule["enforced_by"])

    def test_networks_differ_between_tenants(self):
        a = NetworkAdapter(FakeMonitorRuntime(), "tenant-a", "tenant-a")
        b = NetworkAdapter(FakeMonitorRuntime(), "tenant-b", "tenant-b")
        self.assertTrue(a.assert_no_cross_tenant_network(b)["isolated"])


class ScannerTests(unittest.TestCase):
    @staticmethod
    def report(severities, digest="sha256:" + "d" * 64, available=True, db_age_hours=1.0):
        scanned = NOW
        return ScanReport(
            image_reference="docker.io/library/app:1",
            digest=digest,
            scanned_at=scanned,
            db_updated_at=scanned - timedelta(hours=db_age_hours) if db_age_hours is not None else None,
            severities=severities,
            findings=[
                {"id": "CVE-1", "package": "openssl", "severity": "CRITICAL", "title": "bad"}
            ]
            if severities.get("CRITICAL")
            else [],
            available=available,
            detail="" if available else "scanner unavailable",
        )

    def test_critical_finding_is_denied(self):
        policy = ScanPolicy(deny_severities=("CRITICAL",))
        decision = policy.evaluate(self.report({"CRITICAL": 1}))
        self.assertFalse(decision.allowed)
        self.assertIn("denied severity", decision.reason)

    def test_clean_scan_is_allowed(self):
        policy = ScanPolicy(deny_severities=("CRITICAL",))
        self.assertTrue(policy.evaluate(self.report({"LOW": 3})).allowed)

    def test_unavailable_scan_fails_closed(self):
        policy = ScanPolicy(require_scan=True, fail_closed=True)
        decision = policy.evaluate(self.report({}, available=False))
        self.assertFalse(decision.allowed)
        self.assertIn("unavailable", decision.reason)

    def test_stale_database_is_denied(self):
        policy = ScanPolicy(require_scan=True, max_db_age_hours=24)
        decision = policy.evaluate(self.report({"LOW": 1}, db_age_hours=100))
        self.assertFalse(decision.allowed)
        self.assertIn("stale", decision.reason)

    def test_exception_requires_admin_and_is_audited(self):
        policy = ScanPolicy(deny_severities=("CRITICAL",))
        report = self.report({"CRITICAL": 1})
        with self.assertRaises(ValidationError):
            policy.approve_exception(report, "user", "u1", "please")
        exception = policy.approve_exception(report, "admin", "a1", "accepted risk for lab")
        self.assertTrue(policy.evaluate(report).allowed)
        self.assertEqual(policy.audit_records()[0]["action"], "approve_exception")
        self.assertEqual(exception["digest"], report.digest)

    def test_new_digest_requires_rescan(self):
        previous = self.report({"LOW": 1})
        self.assertTrue(rescan_required(previous, "sha256:" + "e" * 64))
        self.assertFalse(rescan_required(previous, previous.digest))

    def test_scanner_parses_trivy_output(self):
        recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        payload = {
            "Metadata": {
                "RepoDigests": ["sha256:" + "f" * 64],
                "CreatedAt": recent,
                "Version": "0.50.0",
            },
            "Results": [
                {
                    "Vulnerabilities": [
                        {"VulnerabilityID": "CVE-9", "Severity": "CRITICAL", "PkgName": "zlib"}
                    ]
                }
            ],
        }

        def runner(argv):
            return subprocess.CompletedProcess(argv, 0, json.dumps(payload).encode(), b"")

        scanner = TrivyScanner(runner=runner)
        report = scanner.scan("docker.io/library/app:1")
        self.assertTrue(report.available)
        self.assertEqual(report.severities["CRITICAL"], 1)
        self.assertEqual(report.digest, "sha256:" + "f" * 64)
        self.assertLess(report.db_age_hours, 48)

    def test_missing_scanner_is_reported_unavailable(self):
        scanner = TrivyScanner(binary="/nonexistent/trivy")
        report = scanner.scan("docker.io/library/app:1")
        self.assertFalse(report.available)
        self.assertFalse(ScanPolicy().evaluate(report).allowed)


if __name__ == "__main__":
    unittest.main()
