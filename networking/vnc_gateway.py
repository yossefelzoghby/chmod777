"""Binary RFB stream relay; never accepts a host or port from a browser."""
import asyncio
from .network_manager import NetworkError

class VNCTransport:
    def __init__(self,reader,writer): self.reader=reader; self.writer=writer
    async def read(self): return await self.reader.read(65536)
    async def write(self,data): self.writer.write(data); await self.writer.drain()
    async def close(self): self.writer.close(); await self.writer.wait_closed()

async def open_vnc(guest):
    port=guest.vnc_port
    if type(port) is not int or not 5900<=port<=6999: raise NetworkError('INVALID_ENDPOINT','Approved VNC endpoint unavailable')
    # Trusted live inventory must verify this is the selected domain's local listener.
    reader,writer=await asyncio.wait_for(asyncio.open_connection('127.0.0.1',port),timeout=10)
    return VNCTransport(reader,writer)
