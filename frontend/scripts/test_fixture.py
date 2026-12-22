"""Run console_fixture.py in another terminal first; tests only local synthetic protocol."""
import asyncio, struct, json
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

async def main():
    origin = 'http://127.0.0.1:5173'
    async with connect('ws://127.0.0.1:8765/__fixture/ssh', origin=origin) as ws:
        assert 'no shell' in await ws.recv()
        await ws.send(json.dumps({'type':'input','data':'echo hello\r'}))
        out = ''
        for _ in range(20):
            out += await asyncio.wait_for(ws.recv(), 2)
            if 'hello\r\nfixture>' in out: break
        assert 'hello\r\nfixture>' in out
        print('PASS terminal fixture WebSocket handshake and echo')
    async with connect('ws://127.0.0.1:8765/__fixture/vnc', origin=origin, subprotocols=['binary']) as ws:
        assert await ws.recv() == b'RFB 003.008\n'
        await ws.send(b'RFB 003.008\n')
        assert await ws.recv() == b'\x01\x01'
        await ws.send(b'\x01')
        assert await ws.recv() == b'\0'*4
        await ws.send(b'\x01')
        init = await ws.recv()
        w,h = struct.unpack('>HH', init[:4]); assert (w,h) == (640,360)
        await ws.send(struct.pack('>BBHHHH',3,0,0,0,w,h))
        frame = await asyncio.wait_for(ws.recv(), 5)
        assert len(frame) == 16+w*h*4
        print('PASS RFB 3.8 handshake and raw 640×360 framebuffer')
    try:
        async with connect('ws://127.0.0.1:8765/__fixture/ssh', origin='http://bad.example'): pass
    except InvalidStatus as e:
        assert e.response.status_code == 403
        print('PASS disallowed WebSocket origin rejected')
    else:
        raise AssertionError('Unexpected origin accepted')

if __name__ == '__main__': asyncio.run(main())
