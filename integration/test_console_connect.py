import asyncio
import unittest
from integration.console_connect import connect_authorized_ssh, ConsoleSetupEnded


class Browser:
    def __init__(self):
        self.accepted = asyncio.Event()
        self.incoming = asyncio.Queue()
    async def accept(self, subprotocol):
        assert subprotocol == "binary"
        self.accepted.set()
    async def receive(self):
        return await self.incoming.get()


class Remote:
    def __init__(self):
        self.closed = False
    async def close(self):
        self.closed = True


class SSHConsoleTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_upgrade_precedes_slow_guest(self):
        ws = Browser()
        finish = asyncio.Event()
        remote = Remote()
        async def connect():
            await finish.wait()
            return remote
        async def authorized():
            return True
        waiting = asyncio.create_task(connect_authorized_ssh(ws, connect, authorized))
        await asyncio.wait_for(ws.accepted.wait(), 1)
        self.assertFalse(waiting.done())
        finish.set()
        self.assertIs(await waiting, remote)
        self.assertFalse(remote.closed)

    async def test_disconnection_cancels_pending_ssh(self):
        ws = Browser()
        cancelled = asyncio.Event()
        async def connect():
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        async def authorized():
            return True
        task = asyncio.create_task(connect_authorized_ssh(ws, connect, authorized))
        await asyncio.wait_for(ws.accepted.wait(), 1)
        await asyncio.sleep(0)
        await ws.incoming.put({"type": "websocket.disconnect"})
        with self.assertRaises(ConsoleSetupEnded):
            await task
        self.assertTrue(cancelled.is_set())

    async def test_revocation_closes_negotiated_remote(self):
        ws = Browser()
        remote = Remote()
        allowed = True
        async def connect():
            nonlocal allowed
            await asyncio.sleep(0.01)
            allowed = False
            return remote
        async def authorized():
            return allowed
        with self.assertRaises(ConsoleSetupEnded):
            await connect_authorized_ssh(ws, connect, authorized)
        self.assertTrue(remote.closed)
