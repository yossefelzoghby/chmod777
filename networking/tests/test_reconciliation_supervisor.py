"""Portable regressions; no real privileged command, service or VM is executed."""
import configparser
import sqlite3
import stat
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from networking.linux_network_worker import LinuxNetworkWorker, Reservation, TenantPlan
from networking.network_manager import NetworkError, NetworkManager
from networking.production_adapter import CandidateNetworkAdapter
from networking.scripts import reconcile_guard, boot_guard


class InventoryFailureTests(unittest.TestCase):
    def setUp(self):
        self.worker = object.__new__(LinuxNetworkWorker)
        self.vm, self.foreign = str(uuid4()), str(uuid4())
        self.plan = TenantPlan(str(uuid4()), str(uuid4()), '10.240.1.0/24',
                               (Reservation(self.vm, '52:54:00:00:00:01', '10.240.1.10'),))
        self.manifest = {'version':1, 'digest':'old', 'plans':[self.worker._plan_record(self.plan)]}
        self.adapter = CandidateNetworkAdapter(Mock(), self.worker)
        lock = patch.object(self.adapter, 'locked', side_effect=nullcontext)
        lock.start(); self.addCleanup(lock.stop)

    def test_candidate_plans_sqlite_failure_enters_real_recovery_logic(self):
        with patch('networking.production_adapter.candidate_plans', side_effect=sqlite3.OperationalError('private path')), \
             patch.object(self.worker, '_read_manifest', return_value=self.manifest), \
             patch.object(self.worker, 'apply_emergency_hold') as hold, \
             patch.object(self.worker, '_write_manifest') as persist, \
             patch.object(self.worker, 'virsh', side_effect=[self.vm+'\n'+self.foreign, '']) as virsh:
            r = self.adapter.reconcile_networks()
            self.assertFalse(r['admission_allowed']); self.assertTrue(r['inventory_unavailable'])
            self.assertTrue(r['hold_installed']); self.assertEqual(r['suspended'], [self.vm])
            self.assertEqual(r['unknown_active_count'], 1); self.assertFalse(r['isolation_verified'])
            hold.assert_called_once(); self.assertTrue(persist.call_args.args[0]['blocked'])
            self.assertEqual(persist.call_args.args[0]['plans'], self.manifest['plans'])
            virsh.assert_called_with('suspend', self.vm)

    def test_missing_manifest_still_attempts_hold_and_never_suspends_unknown(self):
        with patch('networking.production_adapter.candidate_plans', side_effect=ValueError('bad inventory')), \
             patch.object(self.worker, '_read_manifest', side_effect=NetworkError('FAIL','missing')), \
             patch.object(self.worker, 'apply_emergency_hold') as hold, \
             patch.object(self.worker, '_write_manifest') as persist, \
             patch.object(self.worker, 'virsh', return_value=self.foreign) as virsh:
            r = self.adapter.reconcile_networks()
            self.assertFalse(r['recovery_inventory_available']); self.assertTrue(r['hold_installed'])
            self.assertEqual(r['suspended'], []); self.assertEqual(r['unknown_active_count'], 1)
            hold.assert_called_once(); self.assertTrue(persist.call_args.args[0]['blocked'])
            virsh.assert_called_once_with('list','--uuid')

    def test_corrupt_snapshot_is_not_trusted(self):
        self.manifest['plans'].append(self.manifest['plans'][0])
        with patch.object(self.worker,'_read_manifest',return_value=self.manifest), \
             patch.object(self.worker,'apply_emergency_hold'), patch.object(self.worker,'_write_manifest'), \
             patch.object(self.worker,'virsh',return_value=self.vm) as v:
            r = self.worker.quarantine_inventory_failure()
            self.assertFalse(r['recovery_inventory_available']); self.assertEqual(r['suspended'],[])
            v.assert_called_once_with('list','--uuid')

    def test_loader_failure_is_also_recovered(self):
        with patch.object(self.worker,'quarantine_inventory_failure',return_value={'admission_allowed':False}) as recovery:
            r=self.adapter.reconcile_networks(inventory_loader=Mock(side_effect=OSError('missing ledger')))
            self.assertFalse(r['admission_allowed']); recovery.assert_called_once()

    def test_approval_exception_still_reconciles(self):
        with patch('networking.production_adapter.candidate_plans',return_value=(self.plan,)), \
             patch.object(self.adapter,'_approved',side_effect=OSError('unreadable policy')), \
             patch.object(self.worker,'reconcile_and_quarantine',return_value={'admission_allowed':False}) as reconcile:
            self.adapter.reconcile_networks(); reconcile.assert_called_once_with((self.plan,),policy_digest=None)

    def test_unexpected_reconciliation_error_enters_emergency(self):
        with patch('networking.production_adapter.candidate_plans',return_value=(self.plan,)), \
             patch.object(self.adapter,'_approved',return_value='d'), \
             patch.object(self.worker,'reconcile_and_quarantine',side_effect=RuntimeError('unexpected')), \
             patch.object(self.worker,'emergency_quarantine',return_value={'admission_allowed':False}) as emergency:
            self.adapter.reconcile_networks(); emergency.assert_called_once_with((self.plan,),{'reconciliation_failed':True})

    def test_manifest_write_failure_does_not_skip_hold_or_suspend(self):
        with patch.object(self.worker,'_read_manifest',return_value=self.manifest), \
             patch.object(self.worker,'apply_emergency_hold') as hold, \
             patch.object(self.worker,'_write_manifest',side_effect=OSError('disk full')), \
             patch.object(self.worker,'virsh',side_effect=[self.vm,'']) as v:
            r=self.worker.quarantine_inventory_failure()
            self.assertTrue(r['manifest_hold_failed']); self.assertTrue(r['hold_installed'])
            self.assertEqual(r['suspended'],[self.vm]); hold.assert_called_once(); v.assert_called_with('suspend',self.vm)

    def test_hold_failure_does_not_skip_persistent_block(self):
        with patch.object(self.worker,'_read_manifest',return_value=self.manifest), \
             patch.object(self.worker,'apply_emergency_hold',side_effect=RuntimeError('failed')), \
             patch.object(self.worker,'_write_manifest') as persist, \
             patch.object(self.worker,'virsh',side_effect=NetworkError('FAIL','libvirt down')):
            r=self.worker.quarantine_inventory_failure()
            self.assertTrue(r['hold_failed']); self.assertTrue(r['active_inventory_unavailable'])
            self.assertFalse(r['admission_allowed']); self.assertTrue(persist.call_args.args[0]['blocked'])

    def test_repeat_recovery_confirms_already_paused_guest(self):
        with patch.object(self.worker,'_read_manifest',return_value=self.manifest), \
             patch.object(self.worker,'apply_emergency_hold'), patch.object(self.worker,'_write_manifest'), \
             patch.object(self.worker,'virsh',side_effect=[self.vm,NetworkError('FAIL','already paused'),'paused']):
            r=self.worker.quarantine_inventory_failure()
            self.assertEqual(r['already_suspended'],[self.vm]); self.assertEqual(r['suspend_failed'],[])
            self.assertFalse(r['isolation_verified'])

    def test_failed_suspend_with_unconfirmed_state_requires_escalation(self):
        with patch.object(self.worker,'_read_manifest',return_value=self.manifest), \
             patch.object(self.worker,'apply_emergency_hold'), patch.object(self.worker,'_write_manifest'), \
             patch.object(self.worker,'virsh',side_effect=[self.vm,NetworkError('FAIL','failed'),'running']):
            r=self.worker.quarantine_inventory_failure()
            self.assertEqual(r['suspend_failed'],[self.vm]); self.assertEqual(reconcile_guard.summarize(r)[1],1)


class SupervisorTests(unittest.TestCase):
    def test_periodic_run_uses_adapter_and_loader(self):
        worker=Mock(); loader=Mock(); adapter=Mock(); adapter.reconcile_networks.return_value={'admission_allowed':True}
        with patch.object(reconcile_guard,'CandidateNetworkAdapter',return_value=adapter):
            self.assertTrue(reconcile_guard.run_once(worker,load_inventory=loader)['admission_allowed'])
        adapter.reconcile_networks.assert_called_once_with(inventory_loader=loader)

    def test_fallback_runs_without_ledger(self):
        worker=Mock(); loader=Mock(); adapter=Mock(); adapter.locked.return_value=nullcontext()
        with patch.object(reconcile_guard,'CandidateNetworkAdapter',return_value=adapter):
            reconcile_guard.run_once(worker,load_inventory=loader,emergency=True)
        worker.quarantine_inventory_failure.assert_called_once(); loader.assert_not_called(); adapter.reconcile_networks.assert_not_called()

    def test_missing_ledger_is_not_created(self):
        with tempfile.TemporaryDirectory() as d:
            worker=Mock(); worker._manifest_path.return_value=Path(d)/'policy.json'
            with self.assertRaises(OSError): reconcile_guard.open_existing_ledger(worker)
            self.assertFalse((Path(d)/'planning.db').exists())

    def test_private_existing_ledger_uses_persisted_allocator(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'planning.db'
            NetworkManager(str(path),mode='mock',pool='10.210.0.0/16',excluded=('10.210.0.0/24',))
            worker=Mock(); worker._manifest_path.return_value=Path(d)/'policy.json'
            with patch.object(Path,'lstat',return_value=SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_uid=0)):
                i=reconcile_guard.open_existing_ledger(worker)
            self.assertEqual(str(i.ip.pool),'10.210.0.0/16'); self.assertEqual(str(i.ip.excluded[0]),'10.210.0.0/24')

    def test_untrusted_ledger_rejected_before_sqlite_open(self):
        worker=Mock(); worker._manifest_path.return_value=Path('planning.db').absolute()
        with patch.object(Path,'lstat',return_value=SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_uid=0)), \
             patch.object(reconcile_guard.sqlite3,'connect') as connect:
            with self.assertRaises(NetworkError): reconcile_guard.open_existing_ledger(worker)
            connect.assert_not_called()

    def test_healthy_summary_never_claims_packet_isolation(self):
        record,code=reconcile_guard.summarize({'admission_allowed':True})
        self.assertEqual(code,0); self.assertFalse(record['isolation_verified'])

    def test_blocked_summary_escalates_inventory_unavailable_without_leaking_details(self):
        record,code=reconcile_guard.summarize({'admission_allowed':False,'hold_installed':True,
            'inventory_unavailable':True,'unknown_active_count':1,'raw_error':'private path token'})
        self.assertEqual(code,0); self.assertTrue(record['urgent_escalation']); self.assertNotIn('raw_error',record)
        self.assertFalse(record['isolation_verified'])

    def test_failed_recovery_requests_systemd_fallback(self):
        record,code=reconcile_guard.summarize({'admission_allowed':False,'hold_failed':True,'manifest_hold_failed':True})
        self.assertEqual(code,1); self.assertTrue(record['urgent_escalation']); self.assertEqual(record['status'],'recovery_incomplete')

    def test_service_timer_and_failure_fallback_contract(self):
        directory=Path(__file__).resolve().parents[1]/'firewall_rules'/'systemd'
        def read(filename):
            c=configparser.ConfigParser(interpolation=None); c.read(directory/filename); return c
        service=read('chmod777-network-reconcile.service')
        self.assertEqual(service['Service']['Type'],'oneshot'); self.assertEqual(service['Service']['TimeoutStartSec'],'300')
        self.assertEqual(service['Unit']['OnFailure'],'chmod777-network-emergency.service')
        timer=read('chmod777-network-reconcile.timer'); self.assertEqual(timer['Timer']['Unit'],'chmod777-network-reconcile.service')
        self.assertEqual(timer['Timer']['OnCalendar'],'*-*-* *:*:00,30')
        emergency=read('chmod777-network-emergency.service'); self.assertTrue(emergency['Service']['ExecStart'].endswith('--emergency'))
        self.assertNotIn('OnFailure',emergency['Unit'])
        dropin=read('vm-worker-guard.conf.example'); self.assertIn('chmod777-network-reconcile.timer',dropin['Unit']['Requires'])


if __name__ == '__main__': unittest.main()
