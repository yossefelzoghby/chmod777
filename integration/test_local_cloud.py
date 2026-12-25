"""Fast local contract tests; do not require KVM or touch master images."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from aiohttp.test_utils import TestClient,TestServer
from aiohttp import WSServerHandshakeError
from integration.local_cloud import Cloud,VM,HOST,ORIGIN,COOKIE,make_app,current_catalog
from integration.network_test_support import fake_network_subprocess_exec

class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"assets").mkdir()
        (self.root/"index.html").write_text("test")
        self.profile=dict(id="ubuntu",name="Ubuntu",version="24.04",available=True,reason="",firmware="bios",minimum=dict(vcpu=2,ram_mib=4096,disk_gib=30))
        self.cloud=Cloud(self.root,self.root,{"ubuntu":self.profile})
        self.client=TestClient(TestServer(make_app(self.cloud,self.root,"launch-key","session-key")))
        await self.client.start_server()
        self.headers={"Host":HOST,"Origin":ORIGIN,"Cookie":f"{COOKIE}=session-key"}
    async def asyncTearDown(self):
        await self.client.close()
    async def test_auth_origin_and_ticket(self):
        async with self.client.get("/api/overview",headers={"Host":HOST}) as response:
            self.assertEqual(response.status,401)
        async with self.client.post("/api/login",json={"token":"launch-key"},headers={"Host":HOST,"Origin":"http://bad.invalid"}) as response:
            self.assertEqual(response.status,403)
        async with self.client.post("/api/login",json={"token":"launch-key"},headers={"Host":HOST,"Origin":ORIGIN}) as response:
            self.assertEqual(response.status,200)
            self.assertTrue(response.cookies[COOKIE]["httponly"])
        async with self.client.post("/api/login",json={"token":"launch-key"},headers=self.headers) as response:
            self.assertEqual(response.status,403)
        async with self.client.get("/api/overview",headers=self.headers) as response:
            self.assertEqual(response.status,200)
            self.assertIsNone((await response.json())["vm"])
        async with self.client.post("/api/vm",headers=self.headers,json={"os_id":"../../etc/passwd","name":"invalid"}) as response:
            self.assertEqual(response.status,400)
        self.cloud.vm=VM(self.root,self.profile,"Unit test VM",30)
        self.cloud.vm.state="running"
        endpoint="/api/vm/"+self.cloud.vm.id
        async with self.client.post(endpoint+"/ticket",headers=self.headers) as response:
            self.assertEqual(response.status,200)
            token=(await response.json())["ticket"]
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect(endpoint+"/vnc",headers=self.headers,protocols=["binary","ticket.bad"])
        async def guest(reader,writer):
            writer.write(b"RFB 003.008\n")
            await writer.drain()
            writer.write(await reader.readexactly(12))
            await writer.drain()
            writer.close()
            await writer.wait_closed()
        server=await asyncio.start_server(guest,"127.0.0.1",0)
        port=server.sockets[0].getsockname()[1]
        async def fake_unix(path):
            return await asyncio.open_connection("127.0.0.1",port)
        async with server:
            with patch("integration.local_cloud.asyncio.open_unix_connection",fake_unix):
                async with self.client.ws_connect(endpoint+"/vnc",headers=self.headers,protocols=["binary","ticket."+token]) as ws:
                    self.assertEqual(ws.protocol,"binary")
                    self.assertEqual(await ws.receive_bytes(),b"RFB 003.008\n")
                    await ws.send_bytes(b"RFB 003.008\n")
                    self.assertEqual(await ws.receive_bytes(),b"RFB 003.008\n")
                with self.assertRaises(WSServerHandshakeError):
                    await self.client.ws_connect(endpoint+"/vnc",headers=self.headers,protocols=["binary","ticket."+token])

    async def test_actual_usage_calculation(self):
        vm=VM(self.root,self.profile,"Usage",30)
        vm.state="running"
        vm.last-=3600
        state=vm.view()
        self.assertGreaterEqual(state["runtime_seconds"],3599)
        self.assertAlmostEqual(state["cost_ct"],9.5,places=2)
        vm.state="stopped"
        vm.last-=3600
        state=vm.view()
        self.assertAlmostEqual(state["cost_ct"],11,places=2)

    async def test_vm_lifecycle_contract(self):
        self.profile.update(filename="ubuntu.qcow2",sha="x"*64)
        with patch("integration.local_cloud.verified_master",return_value=30), patch("integration.local_cloud.run_image",return_value=""), patch("integration.local_cloud.free_gib",return_value=55), patch("integration.local_cloud.memory_available_mib",return_value=8192), patch("integration.local_cloud.os.access",return_value=True), patch("integration.local_cloud.os.path.isfile",return_value=True), patch("integration.local_cloud.os.kill",side_effect=ProcessLookupError), patch("pathlib.Path.is_socket",return_value=True), patch("integration.local_cloud.asyncio.create_subprocess_exec",new_callable=AsyncMock,side_effect=fake_network_subprocess_exec):
            await self.cloud.create("ubuntu","Local VM")
            vid=self.cloud.vm.id
            self.assertEqual(self.cloud.vm.state,"running")
            await self.cloud.action(vid,"stop")
            self.assertEqual(self.cloud.vm.state,"stopped")
            await self.cloud.action(vid,"start")
            self.assertEqual(self.cloud.vm.state,"running")
            await self.cloud.action(vid,"stop")
            await self.cloud.action(vid,"delete")
            self.assertIsNone(self.cloud.vm)

    async def test_os_scope(self):
        rows=current_catalog(self.root)
        self.assertEqual(len(rows),10)
        self.assertIn("windows-11",rows)
        self.assertNotIn("windows-10",rows)
        self.assertFalse(rows["windows-11"]["available"])

if __name__=="__main__":
    unittest.main()
