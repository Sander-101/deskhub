"""Claude Code's session states from another machine, for the companion. Standard
library only: it runs on that machine (a home server, a container), not on the PC.

hook_bridge.py keeps one state file per session in ~/.deskhub/claude_sessions/ there,
as it does on the PC. This prints all of them as one JSON line ({session id: state})
whenever one changes, and every 30 s anyway, so the companion can tell a quiet link
from a dead one. The companion starts it over ssh with a key that may run nothing
else (see remote_sessions.py); it ends when the companion hangs up.

Only what hook_bridge stores travels: the state, the project folder name, the
notification text and which tools ran. Never prompts or tool input.
"""
import json
import pathlib
import sys
import time

ROOT = pathlib.Path.home() / ".deskhub" / "claude_sessions"
STALE_S = 2 * 3600     # older sessions are over; the companion drops them too
HEARTBEAT_S = 30


def snapshot(root: pathlib.Path = ROOT, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    out = {}
    for p in root.glob("*.json") if root.is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if now - float(d["updated"]) <= STALE_S:
                out[p.stem] = d
        except (OSError, ValueError, KeyError, TypeError):
            continue   # being written, or not ours
    return out


def main():
    last, sent = None, 0.0
    try:
        while True:
            snap = snapshot()
            if snap != last or time.time() - sent > HEARTBEAT_S:
                sys.stdout.write(json.dumps(snap, separators=(",", ":")) + "\n")
                sys.stdout.flush()
                last, sent = snap, time.time()
            time.sleep(1)
    except (BrokenPipeError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    main()
