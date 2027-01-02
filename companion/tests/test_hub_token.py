"""A wrong token is told apart from a hub that isn't there. The firmware answers
a bad hello by closing the socket, so that is what the stand-in hub does.

    uv run python tests/test_hub_token.py
"""
import asyncio
import json
import logging
import sys

import websockets

from deskhub.lab import HomeAssistant, Lab, Mirror
from deskhub.__main__ import Companion, TokenRefused

TOKEN = "test-token"
problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


async def hub(ws):
    hello = json.loads(await ws.recv())
    if hello.get("token") != TOKEN:
        await ws.close()
        return
    await ws.send('{"type":"hello_ok","version":"fake"}')
    await ws.close()


def companion(port: int, token: str) -> Companion:
    c = Companion.__new__(Companion)    # only what session() touches before the hello is answered
    c.host = f"127.0.0.1:{port}"
    c.url = f"ws://{c.host}/ws"
    c.token = token
    return c


async def outcome(c: Companion) -> str:
    try:
        await c.session()
    except TokenRefused:
        return "refused"
    except Exception as e:
        return type(e).__name__
    return "ended"


async def run_briefly(c: Companion):
    """One pass of run()'s retry loop with every data loop off: (tray statuses, log records)."""
    async def idle():
        pass

    said, logged = [], []
    c.cfg, c.tiles = {}, []
    c.power = c.servers = c.alerts = c.steam = c.github = c.net = None
    c.ha, c.lab, c.mirror = HomeAssistant({}), Lab({}), Mirror({})
    from deskhub.dev import Dev
    c.dev = Dev({})
    from deskhub.lab import PiHole
    c.pihole = PiHole(c.lab, {})
    from deskhub.vpn import Vpn
    c.vpn = Vpn(c.lab, {})
    from deskhub.lab import LabAlarm
    c.lab_alarm = LabAlarm(c.lab)
    c.connected_once = False
    c.stats_loop = c.media_loop = c.calendar_loop = c.claude_loop = idle
    c.on_status = lambda connected, detail: said.append((connected, detail))
    handler = logging.Handler()
    handler.emit = logged.append
    log = logging.getLogger("deskhub")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    task = asyncio.create_task(c.run())
    for _ in range(100):
        if said:
            break
        await asyncio.sleep(0.1)
    task.cancel()
    log.removeHandler(handler)
    return said, logged


async def main():
    async with websockets.serve(hub, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        check(await outcome(companion(port, "change-me")) == "refused", "placeholder token -> TokenRefused")
        check(await outcome(companion(port, "nope")) == "refused", "wrong token -> TokenRefused")
        got = await outcome(companion(port, TOKEN))
        check(got != "refused", f"right token is not a refusal (got {got})")
        for token, word in (("change-me", "not set"), ("nope", "wrong")):
            said, logged = await run_briefly(companion(port, token))
            check(said and said[-1] == (False, f"127.0.0.1:{port} refused the token ({word} in config.toml)"),
                  f"tray status for {token!r}: {said}")
            check(len(logged) == 1 and logged[0].levelno == logging.WARNING and "token" in logged[0].getMessage(),
                  f"one warning for {token!r}: {[r.getMessage() for r in logged]}")
    got = await outcome(companion(port, TOKEN))
    check(got not in ("refused", "ended"), f"no hub at all is not a refusal (got {got})")
    said, logged = await run_briefly(companion(port, TOKEN))
    check(said and said[-1] == (False, f"looking for 127.0.0.1:{port}"), f"tray status with no hub: {said}")
    check(logged and "not reachable" in logged[0].getMessage(), "no hub still logs 'not reachable'")


asyncio.run(main())
print("PROBLEMS:" if problems else "OK", problems if problems else "")
sys.exit(1 if problems else 0)
