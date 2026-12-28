"""The work map page: what the most recent Claude Code session is doing.

hook_bridge.py (run by Claude Code hooks) keeps, per session, which kind of step
ran last ("files", "shell", ...) and the tool's name. This picks the session that
moved last, a busy one before a finished one, and turns it into one message for the board:

    {"type": "map", "active": true, "project": "deskhub", "state": "working",
     "at": [...], "count": [...], "log": [{"st": 2, "name": "Read", "t": 1765981234}]}

"at", "count" and "err" have one entry per station, in STATIONS order: when it was
last used (unix seconds, 0 = not in this session), how often, and whether its latest
step failed. A failed log entry has "fail": true. Only sessions in the
terminal or the desktop app on this PC run the hooks; web sessions aren't seen.
"""
import json
import pathlib
import time

from .text import ascii_fold

STATIONS = ["you", "model", "files", "shell", "network", "browser", "agents", "skills", "tasks", "tools"]
FRESH_S = 30 * 60   # older sessions are not shown
BACKGROUND_S = 2 * 3600   # ...unless background work runs: that can be quiet for long
BUSY_S = 10 * 60    # no step for this long: probably interrupted, which fires no hook
LOG_ROWS = 8


def build_message(sid: str | None, rec: dict | None) -> dict:
    if not rec:
        return {"type": "map", "active": False}
    at, count, err = [0] * len(STATIONS), [0] * len(STATIONS), [False] * len(STATIONS)
    log = []
    for ev in rec.get("events") or []:
        try:
            i, t = STATIONS.index(ev["st"]), int(float(ev["t"]))
        except (KeyError, ValueError, TypeError):
            continue
        fail = bool(ev.get("fail"))
        if t >= at[i]:
            at[i], err[i] = t, fail   # events are oldest first: the latest step decides
        entry = {"st": i, "name": ascii_fold(str(ev.get("name") or ""), 23), "t": t}
        if fail:
            entry["fail"] = True
        log.append(entry)
    for name, n in (rec.get("counts") or {}).items():
        if name in STATIONS and isinstance(n, int):
            count[STATIONS.index(name)] = n
    return {
        "type": "map",
        "active": True,
        "session": (sid or "")[:8],
        "project": ascii_fold(str(rec.get("project") or ""), 39),
        "state": str(rec.get("state") or ""),
        # The machine it runs on, for the centre of the map ("LXC 122"); "" = this PC.
        "device": ascii_fold(str(rec.get("device") or ""), 12),
        "at": at,
        "count": count,
        "err": err,
        "log": log[-LOG_ROWS:][::-1],   # newest first
    }


def is_busy(rec: dict, age: float) -> bool:
    """Working or waiting for an answer, as opposed to finished."""
    return rec.get("state") != "idle" and (age <= BUSY_S or bool(rec.get("background")))


class ClaudeMap:
    def __init__(self, root: pathlib.Path | None = None):
        self.root = root or pathlib.Path.home() / ".deskhub" / "claude_sessions"
        self.msg: dict | None = None   # what the board was last sent

    def latest(self) -> tuple[str | None, dict | None]:
        """The busy session updated most recently, else the finished one."""
        best, best_sid, best_rank = None, None, None
        if not self.root.is_dir():
            return None, None
        now = time.time()
        for p in self.root.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                updated = float(d["updated"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            age = now - updated
            if age > (BACKGROUND_S if d.get("background") else FRESH_S):
                continue
            rank = (is_busy(d, age), updated)
            if best_rank is None or rank > best_rank:
                best, best_sid, best_rank = d, p.stem, rank
        return best_sid, best

    def poll(self) -> dict | None:
        """A new message when something changed, else None."""
        msg = build_message(*self.latest())
        if msg == self.msg:
            return None
        self.msg = msg
        return msg
