import tempfile, unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from integration.local_cloud import Cloud, CloudError
from integration.network_test_support import fake_network_subprocess_exec

class MultiVMTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_lifecycle(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            profile=dict(id='ubuntu',name='Ubuntu',available=True,firmware='bios',filename='ubuntu.qcow2',sha='x'*64,minimum=dict(vcpu=2,ram_mib=2048,disk_gib=20))
            cloud=Cloud(root,root,{'ubuntu':profile});cloud.persistent=True
            with patch('integration.local_cloud.verified_master',return_value=20),patch('integration.local_cloud.run_image'),patch('integration.local_cloud.free_gib',return_value=45),patch('integration.local_cloud.memory_available_mib',return_value=13000),patch('integration.local_cloud.os.cpu_count',return_value=24),patch('integration.local_cloud.os.access',return_value=True),patch('integration.local_cloud.os.path.isfile',return_value=True),patch('integration.local_cloud.os.kill',side_effect=ProcessLookupError),patch('pathlib.Path.is_socket',return_value=True),patch('integration.local_cloud.asyncio.create_subprocess_exec',new_callable=AsyncMock,side_effect=fake_network_subprocess_exec):
                a=await cloud.create('ubuntu','first');b=await cloud.create('ubuntu','second')
                self.assertNotEqual(a.id,b.id);self.assertNotEqual(a.socket,b.socket)
                self.assertEqual(len(cloud.vms),2)
                await cloud.action(a.id,'stop');self.assertEqual(b.state,'running')
                await cloud.action(a.id,'delete');self.assertIs(cloud.require(b.id),b)
                with self.assertRaises(CloudError):cloud.require(a.id)
                await cloud.action(b.id,'stop');await cloud.action(b.id,'delete')
                self.assertFalse(cloud.vms)
