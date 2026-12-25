"""Privileged periodic reconciliation entrypoint; never a web or tenant API.

Only use on the approved Linux test host with reviewed, root-owned code and
private state. The ordinary NetworkManager real-mode guard is unchanged.
"""
import json
import sqlite3
import stat
import sys
from contextlib import closing

from networking.linux_network_worker import LinuxNetworkWorker, fail
from networking.network_manager import NetworkManager
from networking.network_monitor import utc_now
from networking.production_adapter import CandidateNetworkAdapter


def open_existing_ledger(worker):
    """Open the exact private planning ledger, not a newly created empty one.

    Called under the lifecycle lock. The production inventory replacement must
    provide the same trust/serialization guarantees. No caller-defined path.
    """
    path = worker._manifest_path().parent / 'planning.db'
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077:
        fail('Untrusted reconciliation ledger')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)) as conn:
        if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            fail('Reconciliation ledger integrity check failed')
        if conn.execute('PRAGMA foreign_key_check').fetchone() is not None:
            fail('Reconciliation ledger reference check failed')
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'settings', 'networks', 'attachments'} <= tables:
            fail('Reconciliation ledger schema unavailable')
        row = conn.execute("SELECT value FROM settings WHERE key='allocator'").fetchone()
        if row is None:
            fail('Reconciliation allocator settings unavailable')
        config = json.loads(row[0])
        if (not isinstance(config, list) or len(config) != 2
                or not isinstance(config[0], str) or not isinstance(config[1], list)
                or any(not isinstance(x, str) for x in config[1])):
            fail('Invalid reconciliation allocator settings')
    return NetworkManager(str(path), mode='mock', pool=config[0], excluded=tuple(config[1]))


def run_once(worker, *, load_inventory=None, emergency=False):
    """No policy activation/release; every run is serialized with lifecycle."""
    adapter = CandidateNetworkAdapter(None, worker)
    if emergency:
        # Also used by systemd OnFailure when the regular service crashes or
        # times out. No SQLite dependency for emergency recovery.
        with adapter.locked():
            return worker.quarantine_inventory_failure()
    loader = load_inventory if load_inventory is not None else lambda: open_existing_ledger(worker)
    return adapter.reconcile_networks(inventory_loader=loader)


def summarize(report):
    """Bounded safe journal record: no raw exceptions, XML, secrets or commands."""
    if report.get('admission_allowed') is True:
        return {'status':'healthy', 'admission_allowed':True, 'isolation_verified':False}, 0
    failures = [key for key in ('hold_failed', 'manifest_hold_failed', 'active_inventory_unavailable')
                if report.get(key)]
    if report.get('hold_installed') is not True and 'hold_failed' not in failures:
        failures.append('hold_not_confirmed')
    if report.get('suspend_failed'):
        failures.append('guest_suspend_failed')
    # Inventory unavailable or unknown active guests require an operator even
    # if the project-bridge hold was installed. Do not stop unknown domains.
    escalation = bool(failures or report.get('inventory_unavailable')
                      or report.get('reconciliation_failed') or report.get('unknown_active_count')
                      or report.get('recovery_inventory_available') is False)
    record = {'status':'recovery_incomplete' if failures else 'admission_blocked',
              'admission_allowed':False, 'hold_installed':report.get('hold_installed') is True,
              'inventory_unavailable':bool(report.get('inventory_unavailable')),
              'reconciliation_failed':bool(report.get('reconciliation_failed')),
              'suspended_count':len(report.get('suspended', [])),
              'already_suspended_count':len(report.get('already_suspended', [])),
              'unknown_active_count':report.get('unknown_active_count', 0),
              'failures':failures, 'operator_action_required':True,
              'urgent_escalation':escalation, 'isolation_verified':False}
    # Exit nonzero for incomplete recovery so systemd calls the independent
    # emergency service. A reported hold is intentionally not auto-released.
    return record, 1 if failures else 0


def main():
    if sys.argv[1:] not in ([], ['--emergency']):
        return 2
    try:
        report = run_once(LinuxNetworkWorker(), emergency=sys.argv[1:] == ['--emergency'])
        record, code = summarize(report)
    except Exception:
        record, code = {'status':'supervisor_failed','operator_action_required':True,
                        'isolation_verified':False}, 1
    record['timestamp'] = utc_now()
    print(json.dumps(record, sort_keys=True), flush=True,
          file=sys.stderr if record.get('status') != 'healthy' else sys.stdout)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
