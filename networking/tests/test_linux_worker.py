import unittest
from unittest.mock import patch
from uuid import uuid4
from xml.etree.ElementTree import fromstring
from networking.linux_network_worker import TenantPlan, Reservation, render_rules, LinuxNetworkWorker
from networking.network_manager import NetworkError

def plan(subnet='10.240.1.0/24',same=False):
    return TenantPlan(str(uuid4()),str(uuid4()),subnet,(),same)
class LinuxPlanTests(unittest.TestCase):
    def test_xml_identity(self):
        p=plan(); x=fromstring(p.network_xml()); self.assertEqual(x.findtext('uuid'),p.network_id); self.assertEqual(x.find('bridge').get('name'),p.bridge); self.assertEqual(x.find('port').get('isolated'),'yes')
    def test_fixed_dhcp_and_filter(self):
        p=plan(); r=Reservation(str(uuid4()),'52:54:00:00:00:01','10.240.1.10'); p=TenantPlan(p.network_id,p.owner_id,p.subnet,(r,)); x=fromstring(p.interface_xml(r.vm_id)); self.assertEqual(x.find('filterref').get('filter'),'clean-traffic'); self.assertEqual(x.find('filterref/parameter').get('value'),r.ip); self.assertEqual(fromstring(p.network_xml()).find('ip/dhcp/host').get('ip'),r.ip)
    def test_missing_reservation(self):
        with self.assertRaises(NetworkError): plan().interface_xml(str(uuid4()))
    def test_outside_reservation(self):
        p=plan(); r=Reservation(str(uuid4()),'52:54:00:00:00:01','10.240.2.10')
        with self.assertRaises(ValueError): TenantPlan(p.network_id,p.owner_id,p.subnet,(r,))
    def test_duplicate_reservation(self):
        p=plan(); r=Reservation(str(uuid4()),'52:54:00:00:00:01','10.240.1.10')
        with self.assertRaises(ValueError): TenantPlan(p.network_id,p.owner_id,p.subnet,(r,r))
    def test_invalid_subnet(self):
        for subnet in ('8.8.8.0/24','10.240.0.0/16'):
            with self.assertRaises(ValueError): plan(subnet)
    def test_duplicate_subnet(self):
        with self.assertRaises(ValueError): render_rules([plan(),plan()],uplink='eth0')
    def test_private_egress_denied(self):
        with self.assertRaises(ValueError): render_rules([plan()],uplink='eth0',approved_egress=['192.168.0.0/16'])
    def test_management_overlap(self):
        with self.assertRaises(ValueError): render_rules([plan()],uplink='eth0',management=['10.240.0.0/16'])
    def test_injection(self):
        with self.assertRaises(ValueError): render_rules([plan()],uplink='eth0;flush ruleset')
    def test_default_deny(self):
        s=render_rules([plan()],uplink='eth0'); self.assertIn('iifname "c7*" oifname "c7*" drop',s); self.assertIn('meta ibrname "c7*" drop',s); self.assertIn('ct status dnat drop',s); self.assertNotIn('flush ruleset',s); self.assertIn('meta nfproto ipv6 drop',s)
    def test_egress_explicit(self):
        p=plan(); s=render_rules([p],uplink='eth0',approved_egress=['1.1.1.1/32']); self.assertIn(f'iifname "{p.bridge}" oifname "eth0" ip saddr {p.subnet} ip daddr 1.1.1.1/32',s)
    def test_same_tenant_preview(self):
        p=plan(same=True); s=render_rules([p],uplink='eth0'); self.assertIn(f'meta ibrname "{p.bridge}" meta obrname "{p.bridge}" accept',s)
    def test_nonlinux_denied(self):
        with patch('networking.linux_network_worker.sys.platform','win32'):
            with self.assertRaises(NetworkError): LinuxNetworkWorker()
    def test_policy_check_before_create(self):
        w=object.__new__(LinuxNetworkWorker)
        with patch.object(w,'rules_digest',return_value='different'),patch.object(w,'virsh') as v:
            with self.assertRaises(NetworkError): w.create_tenant_network(plan(),policy_digest='expected')
            v.assert_not_called()
    def test_nft_check_failure_no_apply(self):
        w=object.__new__(LinuxNetworkWorker)
        with patch.object(w,'_run',side_effect=NetworkError('FAIL','check failed')) as run:
            with self.assertRaises(NetworkError): w.apply_policy([plan()],uplink='eth0')
            self.assertEqual(run.call_count,1); self.assertEqual(run.call_args.args[:3],('nft','-c','-f'))
    def test_delete_with_reservation_denied(self):
        p=plan(); p=TenantPlan(p.network_id,p.owner_id,p.subnet,(Reservation(str(uuid4()),'52:54:00:00:00:01','10.240.1.10'),)); w=object.__new__(LinuxNetworkWorker)
        with patch.object(w,'virsh') as v:
            with self.assertRaises(NetworkError): w.delete_tenant_network(p)
            v.assert_not_called()
