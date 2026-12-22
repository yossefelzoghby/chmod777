"""Loopback-only protocol fixture. No subprocess, shell, SSH credentials or host access."""
import asyncio, json, struct, sys
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from PIL import Image, ImageDraw, ImageFont
HOST, PORT = '127.0.0.1', 8765
WIDTH, HEIGHT = 640, 360

def screen():
    im = Image.new('RGB', (WIDTH, HEIGHT), '#152238')
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, WIDTH, 45), fill='#25395a')
    f = ImageFont.load_default(size=18)
    d.text((20, 12), 'chmod777 / local VNC fixture', font=f, fill='#e6efff')
    d.rounded_rectangle((40, 75, 600, 305), radius=16, fill='#21324d')
    for y, text in [(104, 'RFB 3.8 PROTOCOL TEST'), (150, 'Synthetic framebuffer - NOT a guest OS'), (192, 'Mouse and keyboard packets are accepted.'), (234, 'No host or guest access is provided.')]:
        d.text((64, y), text, fill='#dce8fb', font=f)
    return im

async def vnc(ws):
    buf = bytearray()
    async def take(n):
        while len(buf) < n:
            msg = await ws.recv()
            if isinstance(msg, str): raise ValueError('Expected binary RFB')
            buf.extend(msg)
        out = bytes(buf[:n]); del buf[:n]; return out
    await ws.send(b'RFB 003.008\n')
    if await take(12) != b'RFB 003.008\n': return
    await ws.send(b'\x01\x01')  # one security type, None; loopback fixture ONLY
    if await take(1) != b'\x01': return
    await ws.send(struct.pack('>I', 0))
    await take(1)
    fmt = struct.pack('>BBBBHHHBBBxxx', 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
    name = b'chmod777 mock VNC fixture'
    await ws.send(struct.pack('>HH', WIDTH, HEIGHT) + fmt + struct.pack('>I', len(name)) + name)
    image = screen()
    pixels = b''.join(bytes((r,g,b,0)) for r,g,b in image.getdata())
    while True:
        msg = (await take(1))[0]
        if msg == 0:  # SetPixelFormat (noVNC defaults to 32-bit BGRX)
            requested = await take(19)
            if requested[3:4] != b'\x20':
                print('Invalid pixel format', requested.hex(), file=sys.stderr, flush=True)
                await ws.close(1003, 'Only 32-bit fixture pixels'); return
        elif msg == 2:  # SetEncodings
            _, count = struct.unpack('>BH', await take(3)); await take(4*count)
        elif msg == 3:  # framebuffer update request
            await take(9)
            await ws.send(struct.pack('>BBHHHHHi', 0, 0, 1, 0, 0, WIDTH, HEIGHT, 0) + pixels)
            await asyncio.sleep(.15)
        elif msg == 4: await take(7)  # KeyEvent
        elif msg == 5: await take(5)  # PointerEvent
        elif msg == 6:
            _, count = struct.unpack('>3sI', await take(7));
            if count > 65536: return
            await take(count)
        else:
            print('Unsupported RFB client message', msg, file=sys.stderr, flush=True)
            await ws.close(1003, 'Unsupported fixture extension'); return

async def terminal(ws):
    await ws.send('\r\nchmod777 local terminal fixture (no shell)\r\nType help, echo TEXT, date, clear or exit.\r\nfixture> ')
    line = ''
    async for raw in ws:
        if not isinstance(raw, str): continue
        try: packet = json.loads(raw)
        except ValueError: continue
        if packet.get('type') != 'input': continue
        for c in str(packet.get('data',''))[:4096]:
            if c in '\r\n':
                cmd, line = line.strip(), ''
                await ws.send('\r\n')
                if cmd == 'exit': await ws.close(); return
                if cmd == 'help': await ws.send('help | echo TEXT | date | clear | exit\r\n')
                elif cmd == 'clear': await ws.send('\x1b[2J\x1b[H')
                elif cmd == 'date': await ws.send('Synthetic clock fixture\r\n')
                elif cmd.startswith('echo '): await ws.send(cmd[5:]+'\r\n')
                elif cmd: await ws.send('Fixture command not supported. No shell execution.\r\n')
                await ws.send('fixture> ')
            elif c in '\x7f\b' and line: line=line[:-1]; await ws.send('\b \b')
            elif c.isprintable() and len(line)<512: line+=c; await ws.send(c)

async def handler(ws):
    try:
        if ws.request.path == '/__fixture/vnc': await vnc(ws)
        elif ws.request.path in ['/__fixture/ssh','/__fixture/terminal']: await terminal(ws)
        else: await ws.close(1008, 'Unknown fixture')
    except (ConnectionClosed, ValueError, struct.error): pass

async def main():
    async with serve(handler, HOST, PORT, origins=['http://127.0.0.1:5173','http://localhost:5173'], max_size=2**20, subprotocols=['binary'], select_subprotocol=lambda conn, subprotocols: 'binary' if 'binary' in subprotocols else None):
        print(f'Local console fixtures at ws://{HOST}:{PORT}', flush=True)
        await asyncio.Future()

if __name__ == '__main__': asyncio.run(main())
