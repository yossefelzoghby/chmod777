"""Keep the browser WebSocket handshake separate from slow guest SSH negotiation."""
import asyncio


class ConsoleSetupEnded(Exception):
    """The browser disconnected or lost authorization before the guest was ready."""


async def connect_authorized_ssh(ws, open_remote, authorized, timeout=130):
    """Called only after the portal has consumed a valid, single-use console ticket."""
    await ws.accept(subprotocol="binary")

    async def watch_authorization():
        while await authorized():
            await asyncio.sleep(0.5)

    async def watch_browser():
        # Do not forward any input before authenticated guest SSH is ready.
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("text") is None or len(msg["text"]) > 256:
                return
            # Old UI versions can send an initial resize before the guest is ready.
            # Discard it. The current UI resends dimensions after the ready message.

    opening = asyncio.create_task(open_remote())
    guard = asyncio.create_task(watch_authorization())
    browser = asyncio.create_task(watch_browser())
    tasks = (opening, guard, browser)
    success = False
    try:
        done, _ = await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if opening not in done or guard in done or browser in done:
            raise ConsoleSetupEnded("SSH connection ended before the guest was ready.")
        remote = opening.result()
        if not await authorized():
            raise ConsoleSetupEnded("SSH authorization ended.")
        success = True
        return remote
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if not success and opening.done() and not opening.cancelled() and opening.exception() is None:
            await opening.result().close()
