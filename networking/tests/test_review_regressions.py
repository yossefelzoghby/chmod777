import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from xml.etree.ElementTree import fromstring, Element, SubElement, tostring
from fastapi.testclient import TestClient
from networking.linux_network_worker import LinuxNetworkWorker,TenantPlan,Reservation
from networking.network_manager import NetworkError
from networking.session_tracker import SessionTracker
from networking.session_manager import SessionManager
from networking.gateway_api import create_app
from networking.standalone_demo.app import MockProvider,A,B,VA,echo_factory

class WorkerReviewTests(unittest.TestCase):
    def setUp(self):
        self.r=Reservation(str(uuid4()),'52:54:00:00:00:01','10.240.1.10')
        self.p=TenantPlan(str(uuid4()),str(uuid4()),'10.240.1.0/24',(self.r,))
        self.w=object.__new__(LinuxNetworkWorker)
    def domain(self):
        root=Element('domain'); dev=SubElement(root,'devices'); dev.append(fromstring(self.p.interface_xml(self.r.vm_id)));return root,dev
    def verify(self,root):
        with patch.object(self.w,'virsh',return_value=tostring(root,encoding='unicode')):
            return self.w.get_vm_network(self.p,self.r.vm_id)
    def test_exact_nic_accepted(self): self.assertEqual(self.verify(self.domain()[0])['reserved_ip'],self.r.ip)
    def test_extra_nic_denied(self):
        root,dev=self.domain(); n=SubElement(dev,'interface',type='bridge');SubElement(n,'source',bridge='virbr0')
        with self.assertRaises(NetworkError): self.verify(root)
    def test_missing_filter_denied(self):
        root,dev=self.domain(); n=dev.find('interface');n.remove(n.find('filterref'))
        with self.assertRaises(NetworkError): self.verify(root)
    def test_bridge_denied(self):
        root,dev=self.domain();dev.find('interface').set('type','bridge')
        with self.assertRaises(NetworkError): self.verify(root)
    def test_wrong_mac_denied(self):
        root,dev=self.domain();dev.find('interface/mac').set('address','52:54:00:00:00:ff')
        with self.assertRaises(NetworkError): self.verify(root)
    def test_hostdev_denied(self):
        root,dev=self.domain();SubElement(dev,'hostdev')
        with self.assertRaises(NetworkError): self.verify(root)
    def test_policy_must_include_plan(self):
        with patch.object(self.w,'rules_digest',return_value='d'),patch.object(self.w,'_read_manifest',return_value={'version':1,'digest':'d','plans':[]}),patch.object(self.w,'virsh') as v:
            with self.assertRaises(NetworkError): self.w.create_tenant_network(self.p,policy_digest='d')
            v.assert_not_called()
    def test_manifest_stale_denied(self):
        with patch.object(self.w,'rules_digest',return_value='d'),patch.object(self.w,'_read_manifest',return_value={'version':1,'digest':'old','plans':[self.w._plan_record(self.p)]}):
            with self.assertRaises(NetworkError): self.w.assert_approved(self.p,'d')
    def test_manifest_exact_plan_accepted(self):
        with patch.object(self.w,'rules_digest',return_value='d'),patch.object(self.w,'_read_manifest',return_value={'version':1,'digest':'d','plans':[self.w._plan_record(self.p)]}): self.w.assert_approved(self.p,'d')
    def test_lease_confirmation(self):
        root,_=self.domain(); xml=tostring(root,encoding='unicode')
        with patch.object(self.w,'virsh',side_effect=[xml,'2099-01-01 00:00:00 '+self.r.mac+' ipv4 '+self.r.ip+'/24 guest -']):
            self.assertEqual(self.w.get_verified_lease(self.p,self.r.vm_id)['lease_state'],'confirmed')
    def test_lease_mismatch_unconfirmed(self):
        root,_=self.domain(); xml=tostring(root,encoding='unicode')
        with patch.object(self.w,'virsh',side_effect=[xml,'2099-01-01 00:00:00 '+self.r.mac+' ipv4 10.240.1.99/24 guest -']):
            self.assertIsNone(self.w.get_verified_lease(self.p,self.r.vm_id)['private_ip'])
    def test_policy_drift_denies_admission(self):
        with patch.object(self.w,'virsh',return_value=self.p.name),patch.object(self.w,'_read_manifest',return_value={'digest':'d','plans':[self.w._plan_record(self.p)]}),patch.object(self.w,'rules_digest',return_value='changed'):
            self.assertFalse(self.w.reconcile_networks([self.p],policy_digest='d')['admission_allowed'])

class SessionReviewTests(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory();self.addCleanup(self.d.cleanup); self.t=SessionTracker(Path(self.d.name)/'db.sqlite3');self.m=SessionManager(self.t,MockProvider(),mode='mock')
        self.headers={'origin':'http://testserver','authorization':'fixture','x-csrf-token':'fixture-csrf'}
        app=create_app(self.m,lambda s:A if s.headers.get('authorization')=='fixture' else None,allowed_origins={'http://testserver'},transport_factory=echo_factory,allow_insecure_mock=True,csrf_validator=lambda s,a:s.headers.get('x-csrf-token')=='fixture-csrf')
        self.c=TestClient(app);self.c.__enter__();self.addCleanup(self.c.__exit__,None,None,None)
    def test_default_three(self):
        for _ in range(3): self.m.create(A,VA,'ssh')
        with self.assertRaises(NetworkError): self.m.create(A,VA,'ssh')
    def test_safe_get_without_origin(self): self.assertEqual(self.c.get('/api/v1/console/sessions',headers={'authorization':'fixture'}).status_code,200)
    def test_safe_get_bad_origin_denied(self): self.assertEqual(self.c.get('/api/v1/console/sessions',headers={'authorization':'fixture','origin':'http://evil.invalid'}).status_code,403)
    def test_create_csrf_missing_and_invalid(self):
        for h in ({'origin':'http://testserver','authorization':'fixture'},{**self.headers,'x-csrf-token':'bad'}): self.assertEqual(self.c.post('/api/v1/console/sessions',headers=h,json={'vm_id':VA,'method':'ssh'}).status_code,403)
        self.assertEqual(self.c.post('/api/v1/console/sessions',headers=self.headers,json={'vm_id':VA,'method':'ssh'}).status_code,200)
    def test_delete_csrf(self):
        x=self.m.create(A,VA,'ssh'); path='/api/v1/console/sessions/'+x['session_id']
        self.assertEqual(self.c.delete(path,headers={'origin':'http://testserver','authorization':'fixture'}).status_code,403)
        self.assertEqual(self.c.delete(path,headers=self.headers).status_code,200)
    def test_pagination(self):
        for _ in range(2): self.m.create(A,VA,'ssh')
        self.assertEqual(len(self.c.get('/api/v1/console/sessions?limit=1&offset=1',headers=self.headers).json()),1)
        self.assertEqual(self.c.get('/api/v1/console/sessions?limit=0',headers=self.headers).status_code,400)
    def test_audit_replay_wrong_owner_no_secret(self):
        x=self.m.create(A,VA,'ssh')
        with self.assertRaises(NetworkError): self.m.connect(B,x['session_id'],'ssh',x['ticket'])
        self.m.connect(A,x['session_id'],'ssh',x['ticket'])
        with self.assertRaises(NetworkError): self.m.connect(A,x['session_id'],'ssh',x['ticket'])
        events=self.t.audit_events();self.assertIn('wrong_owner',[e['reason'] for e in events]);self.assertIn('replayed_ticket',[e['reason'] for e in events]);self.assertNotIn(x['ticket'],str(events))
    def test_simulated_event_flag(self):
        self.m.create(A,VA,'ssh'); self.assertTrue(self.t.pending_events()[0]['simulated'])

class RecoveryReviewTests(unittest.TestCase):
    def test_hold_on_missing_rules(self):
        w=object.__new__(LinuxNetworkWorker)
        p=TenantPlan(str(uuid4()),str(uuid4()),'10.240.2.0/24',(Reservation(str(uuid4()),'52:54:00:00:00:02','10.240.2.10'),))
        with patch.object(w,'reconcile_networks',side_effect=NetworkError('FAIL','unavailable')),patch.object(w,'_write_manifest') as write:
            r=w.reconcile_and_hold([p],policy_digest='d')
            self.assertFalse(r['admission_allowed']);self.assertFalse(r['quarantine_applied']);self.assertEqual(r['quarantine_required'],[p.reservations[0].vm_id]);self.assertTrue(write.call_args.args[0]['blocked'])
    def test_blocked_manifest_denies(self):
        w=object.__new__(LinuxNetworkWorker);p=TenantPlan(str(uuid4()),str(uuid4()),'10.240.2.0/24')
        with patch.object(w,'rules_digest',return_value='d'),patch.object(w,'_read_manifest',return_value={'version':1,'digest':'d','blocked':True,'plans':[w._plan_record(p)]}):
            with self.assertRaises(NetworkError): w.assert_approved(p,'d')
