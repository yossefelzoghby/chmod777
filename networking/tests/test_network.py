import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET
from networking import NetworkManager, NetworkError, TrustedContext
from networking.firewall_manager import FirewallManager, FirewallPolicy

class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.db=str(Path(self.temp.name)/'network.db')
        self.m=NetworkManager(self.db,mode='mock')
        self.a=TrustedContext(str(uuid4()),True); self.b=TrustedContext(str(uuid4()),True)
        self.na=self.m.create_tenant_network(self.a); self.nb=self.m.create_tenant_network(self.b)
        self.vm=str(uuid4()); self.mac='52:54:00:12:34:56'
    def attach(self):
        return self.m.attach_vm_network(self.vm,self.na['network_id'],self.mac,self.a,trusted_vm_owner=self.a.actor_id)
    def test_unique_subnets(self):
        self.assertNotEqual(self.na['subnet'],self.nb['subnet'])
    def test_idempotent_create(self):
        self.assertEqual(self.na,self.m.create_tenant_network(self.a))
    def test_persistence(self):
        self.assertEqual(self.na,NetworkManager(self.db,mode='mock').create_tenant_network(self.a))
    def test_concurrent_create(self):
        user=TrustedContext(str(uuid4()),True)
        with ThreadPoolExecutor(8) as e:
            result=list(e.map(lambda _:self.m.create_tenant_network(user),range(16)))
        self.assertEqual(len({r['network_id'] for r in result}),1)
    def test_concurrent_different_owners(self):
        with ThreadPoolExecutor(8) as e:
            result=list(e.map(self.m.create_tenant_network,[TrustedContext(str(uuid4()),True) for _ in range(16)]))
        self.assertEqual(len({r['subnet'] for r in result}),16)
    def test_assignment(self):
        self.assertTrue(self.m.validate_network_assignment(self.na['network_id'],self.a.actor_id))
        self.assertFalse(self.m.validate_network_assignment(self.na['network_id'],self.b.actor_id))
    def test_disabled(self):
        with self.assertRaisesRegex(NetworkError,'inactive'): self.m.create_tenant_network(TrustedContext(self.a.actor_id,False))
    def test_wrong_owner(self):
        with self.assertRaises(NetworkError): self.m.get_network_metrics(self.na['network_id'],self.b)
    def test_vm_ownership(self):
        with self.assertRaises(NetworkError): self.m.attach_vm_network(self.vm,self.na['network_id'],self.mac,self.a,trusted_vm_owner=self.b.actor_id)
    def test_attachment_idempotency(self):
        self.assertEqual(self.attach(),self.attach()); self.assertIsNone(self.m.get_vm_network(self.vm,self.a)['private_ip'])
    def test_attachment_visibility(self):
        self.attach()
        with self.assertRaises(NetworkError): self.m.get_vm_network(self.vm,self.b)
    def test_duplicate_mac(self):
        self.attach()
        with self.assertRaises(NetworkError): self.m.attach_vm_network(str(uuid4()),self.nb['network_id'],self.mac,self.b,trusted_vm_owner=self.b.actor_id)
    def test_invalid_mac(self):
        with self.assertRaises(NetworkError): self.m.attach_vm_network(self.vm,self.na['network_id'],'ff:ff:ff:ff:ff:ff',self.a,trusted_vm_owner=self.a.actor_id)
    def test_release_and_delete(self):
        self.attach()
        with self.assertRaises(NetworkError): self.m.delete_tenant_network(self.na['network_id'],self.a)
        with self.assertRaises(NetworkError): self.m.release_vm_network(self.vm,self.a,resources_released=False)
        self.m.release_vm_network(self.vm,self.a,resources_released=True)
        self.m.delete_tenant_network(self.na['network_id'],self.a)
        self.assertFalse(self.m.validate_network_assignment(self.na['network_id'],self.a.actor_id))
    def test_mock_metrics(self):
        self.assertIsNone(self.m.get_network_metrics(self.na['network_id'],self.a)['rx_bytes'])
        with self.assertRaises(NetworkError): self.m.get_host_network(self.a)
        self.assertTrue(self.m.get_host_network(TrustedContext(self.a.actor_id,True,frozenset({'host.metrics'})))['simulated'])
    def test_xml(self):
        root=ET.fromstring(self.m.preview_network_xml(self.na['network_id'],self.a))
        self.assertEqual(root.findtext('uuid'),self.na['network_id']); self.assertEqual(root.find('forward').get('mode'),'nat')
    def test_reconcile(self):
        self.attach(); report=self.m.reconcile_networks(); self.assertTrue(report['integrity_ok']); self.assertFalse(report['real_state_verified']); self.assertEqual(report['attachment_count'],1)
    def test_real_fail_closed(self):
        with self.assertRaises(NetworkError): NetworkManager(self.db,mode='real')
    def test_allocator_config_mismatch(self):
        with self.assertRaises(NetworkError): NetworkManager(self.db,mode='mock',pool='10.241.0.0/16')
    def test_pool_exhaustion(self):
        m=NetworkManager(str(Path(self.temp.name)/'small.db'),mode='mock',pool='10.250.0.0/24'); m.create_tenant_network(self.a)
        with self.assertRaises(NetworkError): m.create_tenant_network(self.b)
    def test_excluded_subnet(self):
        m=NetworkManager(str(Path(self.temp.name)/'excluded.db'),mode='mock',pool='10.250.0.0/23',excluded=('10.250.0.0/24',))
        self.assertEqual(m.create_tenant_network(self.a)['subnet'],'10.250.1.0/24')
    def test_firewall_model(self):
        from ipaddress import ip_network
        src=str(ip_network(self.na['subnet']).network_address+10)
        dst_b=str(ip_network(self.nb['subnet']).network_address+10)
        f=FirewallManager(FirewallPolicy(('192.168.1.0/24',),('0.0.0.0/0',)))
        args=dict(network=self.na,source=src,source_mac=self.mac,assigned_ip=src,assigned_mac=self.mac,destination='1.1.1.1',protocol='tcp',port=443,tenant_subnets=(self.na['subnet'],self.nb['subnet']),host_addresses=('10.99.0.1',))
        def check(**changes): return f.allows(**(args|changes))
        self.assertTrue(check()); self.assertFalse(check(destination=dst_b)); self.assertFalse(check(destination='192.168.1.100')); self.assertFalse(check(destination='10.99.0.1')); self.assertFalse(check(destination='::1')); self.assertFalse(check(source='1.2.3.4')); self.assertFalse(check(source_mac='52:54:00:00:00:01')); self.assertTrue(check(destination=self.na['gateway'],port=53)); self.assertFalse(check(destination=self.na['gateway'],port=22))
        self.assertFalse(check(destination=str(ip_network(self.na['subnet']).network_address+11)))
        f=FirewallManager(FirewallPolicy((),(),same_tenant=True)); self.assertTrue(check(destination=str(ip_network(self.na['subnet']).network_address+11))); self.assertFalse(check())

if __name__=='__main__': unittest.main()
