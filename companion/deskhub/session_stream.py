"""Claude Code's session states and token usage from another machine, for the companion. Standard
library only: it runs on that machine (a home server, a container), not on the PC.

hook_bridge.py keeps one state file per session in ~/.deskhub/claude_sessions/ there,
as it does on the PC. This prints all of them as one JSON line ({session id: state})
whenever one changes, and every 30 s anyway, so the companion can tell a quiet link
from a dead one. The companion starts it over ssh with a key that may run nothing
else (see remote_sessions.py); it ends when the companion hangs up.

With claude_usage.py next to this file, a line also has "_usage" when the token counts
of this machine's sessions changed (looked at once a minute), so the AI page can add
them to the PC's. Without it only the states are sent.

Only what hook_bridge stores travels: the state, the project folder name and branch,
the notification text and which tools ran; plus token counts per model and time.
Never prompts or tool input.
"""
import json
import pathlib
import sys
import time

try:
    from claude_usage import ClaudeUsage            # installed: next to this file
except ImportError:
    try:
        from deskhub.claude_usage import ClaudeUsage    # from the repo (tests)
    except ImportError:
        ClaudeUsage = None

ROOT = pathlib.Path.home() / ".deskhub" / "claude_sessions"
STALE_S = 2 * 3600     # older sessions are over; the companion drops them too
HEARTBEAT_S = 30
USAGE_S = 60
USAGE_KEY = "_usage"   # not a session id: those have no underscore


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


def send(line: dict):
    sys.stdout.write(json.dumps(line, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main():
    last, sent = None, 0.0
    usage = ClaudeUsage() if ClaudeUsage else None
    rows, looked = None, 0.0
    try:
        while True:
            snap = snapshot()
            if snap != last or time.time() - sent > HEARTBEAT_S:
                send(snap)
                last, sent = snap, time.time()
            # After the states: the first look reads every transcript and takes a while.
            if usage and time.time() - looked > USAGE_S:
                try:
                    new = usage.usage_rows()
                except Exception:
                    new = rows   # the states matter more than the counts
                looked = time.time()
                if new != rows:
                    send({**snap, USAGE_KEY: new})
                    rows = new
            time.sleep(1)
    except (BrokenPipeError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    main()
