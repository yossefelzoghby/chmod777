import unittest, tempfile
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch, Mock
from xml.etree.ElementTree import fromstring, tostring, SubElement
from networking.network_manager import NetworkManager, NetworkError, TrustedContext
from networking.linux_network_worker import LinuxNetworkWorker, Reservation, TenantPlan
from networking.production_adapter import CandidateNetworkAdapter, candidate_plans

class CandidateTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.path=str(Path(d.name)/'planning.db')
        self.i=NetworkManager(self.path,mode='mock');self.a=TrustedContext(str(uuid4()),True);self.b=TrustedContext(str(uuid4()),True)
        self.n=self.i.create_tenant_network(self.a)['network_id'];self.vm=str(uuid4())
        self.w=object.__new__(LinuxNetworkWorker);self.c=CandidateNetworkAdapter(self.i,self.w)
        self.lock=patch.object(self.c,'locked',side_effect=nullcontext);self.lock.start();self.addCleanup(self.lock.stop)
    def attach(self,vm,mac): self.i.attach_vm_network(vm,self.n,mac,self.a,trusted_vm_owner=self.a.actor_id)
    def approval(self):
        p=candidate_plans(self.i)
        return patch.multiple(self.w,_read_manifest=Mock(return_value={'version':1,'plans':[self.w._plan_record(x) for x in p],'digest':'d'}),rules_digest=Mock(return_value='d'))
    def test_stable_reservations_restart(self):
        self.attach(self.vm,'52:54:00:00:01:01');p=candidate_plans(self.i)[0];old=p.reservations[0]
        self.attach(str(uuid4()),'52:54:00:00:01:02');q=candidate_plans(NetworkManager(self.path,mode='mock'))[0]
        self.assertIn(old,q.reservations);self.assertEqual(len({r.ip for r in q.reservations}),2)
    def test_release_reservation_after_trusted_release(self):
        self.attach(self.vm,'52:54:00:00:01:01');candidate_plans(self.i)
        self.i.release_vm_network(self.vm,self.a,resources_released=True);self.assertFalse(candidate_plans(self.i)[0].reservations)
    def test_stage_policy_denied_when_domains_running(self):
        with patch.object(self.w,'virsh',return_value=self.vm),patch.object(self.w,'apply_policy') as apply:
            with self.assertRaises(NetworkError):self.c.stage_policy(uplink='eth0')
            apply.assert_not_called()
    def test_stage_policy_installs_hold_before_rules(self):
        order=[]
        with patch.object(self.w,'virsh',return_value=''),patch.object(self.w,'apply_emergency_hold',side_effect=lambda:order.append('hold')),patch.object(self.w,'apply_policy',side_effect=lambda *a,**kw:order.append('policy') or 'd'):
            self.assertEqual(self.c.stage_policy(uplink='eth0'),'d');self.assertEqual(order,['hold','policy'])
    def test_create_approved(self):
        with self.approval(),patch.object(self.w,'create_tenant_network') as create:
            self.assertFalse(self.c.create_tenant_network(self.n,self.a)['simulated']);create.assert_called_once()
    def test_create_wrong_owner(self):
        with patch.object(self.w,'create_tenant_network') as create:
            with self.assertRaises(NetworkError):self.c.create_tenant_network(self.n,self.b)
            create.assert_not_called()
    def test_changed_plan_denied(self):
        with self.approval(),patch.object(self.w,'create_tenant_network') as create:
            self.attach(self.vm,'52:54:00:00:01:01')
            with self.assertRaises(NetworkError):self.c.create_tenant_network(self.n,self.a)
            create.assert_not_called()
    def test_delete_failure_keeps_allocation(self):
        with self.approval(),patch.object(self.w,'delete_tenant_network',side_effect=NetworkError('FAIL','failed')):
            with self.assertRaises(NetworkError):self.c.delete_tenant_network(self.n,self.a)
        self.assertTrue(self.i.validate_network_assignment(self.n,self.a.actor_id))
    def test_delete_success_releases_allocation(self):
        with self.approval(),patch.object(self.w,'delete_tenant_network'):
            self.c.delete_tenant_network(self.n,self.a)
        self.assertFalse(self.i.validate_network_assignment(self.n,self.a.actor_id))
    def test_delete_reservation_denied(self):
        self.attach(self.vm,'52:54:00:00:01:01')
        with self.approval(),patch.object(self.w,'delete_tenant_network') as delete:
            with self.assertRaises(NetworkError):self.c.delete_tenant_network(self.n,self.a)
            delete.assert_not_called()
    def test_attach_requires_approved_reservation(self):
        self.attach(self.vm,'52:54:00:00:01:01')
        with self.approval():
            self.assertEqual(fromstring(self.c.attach_vm_network(self.vm,self.n,self.a)).find('source').get('network'),'c7-'+self.n)
            with self.assertRaises(NetworkError):self.c.attach_vm_network(str(uuid4()),self.n,self.a)
    def test_hold_denies_start(self):
        self.attach(self.vm,'52:54:00:00:01:01')
        with self.approval(),patch.object(self.w,'quarantine_present',return_value=True),patch.object(self.w,'assert_start_allowed') as start:
            with self.assertRaises(NetworkError):self.c.assert_start_allowed(self.vm,self.a)
            start.assert_not_called()
    def test_unavailable_metrics_not_zero(self):
        with self.approval(),patch.object(self.w,'verify_network_definition'),patch.object(self.w,'get_network_metrics',side_effect=NetworkError('FAIL','missing')):
            r=self.c.get_network_metrics(self.n,self.a);self.assertFalse(r['available']);self.assertIsNone(r['rx_bytes'])
    def test_host_metrics_require_permission(self):
        with patch.object(self.w,'get_host_network') as host:
            with self.assertRaises(NetworkError):self.c.get_host_network(self.a)
            host.assert_not_called()

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.w=object.__new__(LinuxNetworkWorker);self.vm=str(uuid4());self.p=TenantPlan(str(uuid4()),str(uuid4()),'10.240.1.0/24',(Reservation(self.vm,'52:54:00:00:01:01','10.240.1.10'),))
    def test_hold_rules_project_only(self):
        rules=self.w.emergency_rules();self.assertIn('iifname "c7*" drop',rules);self.assertIn('oifname "c7*" drop',rules);self.assertIn('meta ibrname "c7*" drop',rules);self.assertNotIn('flush ruleset',rules)
    def test_check_before_hold_apply(self):
        with patch.object(self.w,'_run',side_effect=NetworkError('FAIL','syntax')) as run:
            with self.assertRaises(NetworkError):self.w.apply_emergency_hold()
            self.assertEqual(run.call_count,1)
    def test_quarantine_on_unknown_status(self):
        with patch.object(self.w,'_run',side_effect=NetworkError('FAIL','unavailable')):self.assertTrue(self.w.quarantine_present())
    def test_suspend_only_known_active_guest(self):
        foreign=str(uuid4())
        with patch.object(self.w,'reconcile_and_hold',return_value={'admission_allowed':False}),patch.object(self.w,'_write_manifest'),patch.object(self.w,'apply_emergency_hold'),patch.object(self.w,'virsh',side_effect=[self.vm+'\n'+foreign,'']) as v:
            r=self.w.reconcile_and_quarantine([self.p],policy_digest=None)
            self.assertTrue(r['hold_installed']);self.assertEqual(r['suspended'],[self.vm]);self.assertFalse(r['isolation_verified']);v.assert_called_with('suspend',self.vm)
    def test_failed_hold_reported_and_still_attempt_suspend(self):
        with patch.object(self.w,'reconcile_and_hold',return_value={'admission_allowed':False}),patch.object(self.w,'_write_manifest'),patch.object(self.w,'apply_emergency_hold',side_effect=NetworkError('FAIL','failed')),patch.object(self.w,'virsh',side_effect=[self.vm,NetworkError('FAIL','failed')]):
            r=self.w.reconcile_and_quarantine([self.p],policy_digest=None);self.assertFalse(r['admission_allowed']);self.assertTrue(r['hold_failed']);self.assertEqual(r['suspend_failed'],[self.vm])
    def test_network_definition_verified_both(self):
        with patch.object(self.w,'virsh',return_value=self.p.network_xml()) as v:
            self.assertTrue(self.w.verify_network_definition(self.p));self.assertEqual(v.call_count,2);self.assertEqual(v.call_args.args[-1],'--inactive')
    def test_unapproved_dhcp_range_denied(self):
        x=fromstring(self.p.network_xml());SubElement(x.find('ip/dhcp'),'range',start='10.240.1.20',end='10.240.1.25')
        with patch.object(self.w,'virsh',return_value=tostring(x,encoding='unicode')):
            with self.assertRaises(NetworkError):self.w.verify_network_definition(self.p)
    def test_persistent_nic_checks_inactive(self):
        with patch.object(self.w,'get_vm_network') as n:
            self.w.verify_persistent_nic(self.p,self.vm);n.assert_called_once_with(self.p,self.vm,inactive=True)
