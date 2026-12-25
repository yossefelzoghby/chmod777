import unittest
from types import SimpleNamespace
from integration.admission import within_quota

class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.q = SimpleNamespace(vms=3, containers=5, vcpu=32, ram_mib=16384, disk_gib=200)
        self.d = {'vms':[dict(cpu=16,ram_mib=8192,disk_gib=30)], 'containers':[]}
    def test_mixed_cpu_limit(self):
        self.assertTrue(within_quota(self.q,self.d,kind='container',cpu=4,ram=256,disk=1))
        self.assertFalse(within_quota(self.q,self.d,kind='container',cpu=4.25,ram=256,disk=1))
    def test_ram_limit(self):
        self.assertFalse(within_quota(self.q,self.d,kind='vm',cpu=2,ram=4097,disk=20))
    def test_reduced_quota(self):
        self.q.vcpu=8
        self.assertFalse(within_quota(self.q,self.d))
    def test_missing_quota(self):
        self.assertFalse(within_quota(None,self.d))
    def test_count(self):
        self.q.vms=1
        self.assertFalse(within_quota(self.q,self.d,kind='vm'))
        self.assertTrue(within_quota(self.q,self.d,kind='container',cpu=1))
    def test_disk(self):
        self.assertFalse(within_quota(self.q,self.d,kind='container',disk=171))
    def test_invalid_snapshot(self):
        self.assertFalse(within_quota(self.q,{}))
        self.assertFalse(within_quota(self.q,{'vms':[dict(cpu='NaN',ram_mib=1,disk_gib=1)]}))
