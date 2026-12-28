"""Claude Code token usage, read from the local session transcripts.

Claude Code writes one JSONL file per session under ~/.claude/projects/. Each
assistant message carries the API `usage` object. Only token counts, model
names and timestamps are read; message text is never looked at or sent.

Claude Code sessions on another machine have their transcripts there. session_stream.py
runs this file on that machine and sends usage_rows(); set_remote() adds them here.

The transcript format is not a documented API, so this may need updating if
Claude Code changes it.
"""
import datetime as dt
import json
import logging
import pathlib
import time

log = logging.getLogger(__name__)

BLOCK = dt.timedelta(hours=5)
HISTORY_DAYS = 7
ROW_S = 5 * 60   # usage_rows() adds up the messages of this many seconds


STATUS_FILE = pathlib.Path.home() / ".deskhub" / "claude_status.json"


def read_limits() -> dict:
    """Plan limits saved by statusline_bridge.py (Claude Code's documented
    `rate_limits` status line data). Windows whose reset time has passed are dropped."""
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    now = time.time()
    out = {}
    for name in ("five_hour", "seven_day"):
        w = (data.get("rate_limits") or {}).get(name) or {}
        pct, reset = w.get("used_percentage"), w.get("resets_at")
        if isinstance(pct, (int, float)) and isinstance(reset, (int, float)) and reset > now:
            out[name] = {"pct": round(float(pct), 1), "reset": int(reset)}
    if out:
        out["updated"] = int(data.get("updated", 0))
    return out


def _model_family(model: str) -> str:
    m = (model or "").lower()
    for fam in ("fable", "opus", "sonnet", "haiku"):
        if fam in m:
            return fam.title()
    return "Other"


class ClaudeUsage:
    def __init__(self, root: pathlib.Path | None = None, live=None):
        self.live = live  # optional claude_live.LiveLimits
        self.root = root or pathlib.Path.home() / ".claude" / "projects"
        self._offsets: dict[pathlib.Path, int] = {}
        self._seen: set[str] = set()
        # (timestamp, family, input, output, cache_create, cache_read)
        self._entries: list[tuple[dt.datetime, str, int, int, int, int]] = []
        # Other machines' usage by name: the same, with the number of messages last.
        self._remote: dict[str, list[tuple[dt.datetime, str, int, int, int, int, int]]] = {}

    def usage_rows(self) -> list[list]:
        """This machine's usage of the last HISTORY_DAYS for another machine's
        set_remote(): [last message (unix s), model family, input, output,
        cache_create, cache_read, messages], one row per ROW_S and family."""
        self._scan()
        horizon = time.time() - HISTORY_DAYS * 86400
        rows: dict[tuple[int, str], list] = {}
        for ts, fam, *counts in self._entries:
            t = int(ts.timestamp())
            if t < horizon:
                continue
            row = rows.setdefault((t // ROW_S, fam), [t, fam, 0, 0, 0, 0, 0])
            row[0] = max(row[0], t)
            for i, n in enumerate((*counts, 1), start=2):
                row[i] += n
        return [rows[k] for k in sorted(rows)]

    def set_remote(self, name: str, rows):
        """Replace the usage of the machine called name with its usage_rows()."""
        out = []
        for r in rows if isinstance(rows, list) else []:
            try:
                t, fam, *counts = r
                inp, outp, cc, cr, msgs = (max(0, int(n)) for n in counts)
                out.append((dt.datetime.fromtimestamp(float(t), dt.timezone.utc), _model_family(str(fam)),
                            inp, outp, cc, cr, msgs))
            except (TypeError, ValueError, OverflowError, OSError):
                continue
        self._remote[name] = out

    def _scan(self):
        if not self.root.is_dir():
            return
        cutoff = time.time() - (HISTORY_DAYS + 1) * 86400
        for path in self.root.glob("**/*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                continue
            start = self._offsets.get(path, 0)
            if st.st_size < start:  # file was rewritten
                start = 0
            if st.st_size == start:
                continue
            try:
                with open(path, "rb") as f:
                    f.seek(start)
                    data = f.read()
            except OSError:
                continue
            # Only consume complete lines; a partial last line is re-read next time.
            end = data.rfind(b"\n") + 1
            self._offsets[path] = start + end
            for line in data[:end].splitlines():
                self._ingest(line)

    def _ingest(self, line: bytes):
        if b'"usage"' not in line:
            return
        try:
            d = json.loads(line)
        except ValueError:
            return
        if d.get("type") != "assistant":
            return
        msg = d.get("message")
        if not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
            return
        # The same response can be written more than once while it streams.
        key = f"{msg.get('id')}:{d.get('requestId')}"
        if key in self._seen:
            return
        self._seen.add(key)
        try:
            ts = dt.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            return
        u = msg["usage"]
        self._entries.append((
            ts, _model_family(msg.get("model")),
            int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0),
            int(u.get("cache_creation_input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0),
        ))

    @staticmethod
    def _current_block(entries, now: dt.datetime):
        """Usage windows start at the hour of the first message after the previous
        window ended, and last five hours."""
        start = None
        for e in entries:
            if start is None or e[0] >= start + BLOCK:
                start = e[0].replace(minute=0, second=0, microsecond=0)
        if start is None or now >= start + BLOCK:
            return None
        return start

    def _limits(self, last_active) -> dict:
        """Status line readings, or live ones when enabled and newer."""
        limits = read_limits()
        if self.live is not None:
            recent = (last_active is not None and
                      dt.datetime.now(dt.timezone.utc) - last_active < dt.timedelta(minutes=15))
            live = self.live.get(active=recent)
            if live and live.get("updated", 0) >= limits.get("updated", 0):
                limits = live
            if not limits and self.live.signed_out:
                # Nothing to show and nothing coming: the board says to sign in again.
                limits = {"signin": True}
        return limits

    def snapshot(self) -> dict:
        self._scan()
        now = dt.datetime.now(dt.timezone.utc)
        horizon = now - dt.timedelta(days=HISTORY_DAYS)
        self._entries = sorted(e for e in self._entries if e[0] >= horizon)
        entries = [(*e, 1) for e in self._entries]
        for rows in list(self._remote.values()):
            entries += [e for e in rows if e[0] >= horizon]
        entries.sort()

        local_today = dt.datetime.now().astimezone().date()
        days = [local_today - dt.timedelta(days=i) for i in range(HISTORY_DAYS - 1, -1, -1)]
        per_day = {d: 0 for d in days}
        today = {"tokens": 0, "output": 0, "messages": 0}
        models: dict[str, int] = {}
        last_hour = 0
        for ts, fam, inp, out, cc, cr, msgs in entries:
            total = inp + out + cc + cr
            day = ts.astimezone().date()
            if day in per_day:
                per_day[day] += total
            if day == local_today:
                today["tokens"] += total
                today["output"] += out
                today["messages"] += msgs
                models[fam] = models.get(fam, 0) + total
            if now - ts <= dt.timedelta(hours=1):
                last_hour += total

        block = {"active": False}
        start = self._current_block(entries, now)
        if start is not None:
            tokens = messages = 0
            for ts, _, inp, out, cc, cr, msgs in entries:
                if ts >= start:
                    tokens += inp + out + cc + cr
                    messages += msgs
            block = {
                "active": True,
                "start": int(start.timestamp()),
                "reset": int((start + BLOCK).timestamp()),
                "tokens": tokens,
                "messages": messages,
            }

        last = entries[-1][0] if entries else None
        return {
            "limits": self._limits(last),
            "type": "claude",
            "today": today,
            "block": block,
            "last_hour": last_hour,
            "days": [per_day[d] for d in days],
            "models": [{"name": k, "tokens": v}
                       for k, v in sorted(models.items(), key=lambda kv: -kv[1]) if v > 0][:4],
            "last_active": int(last.timestamp()) if last else 0,
        }
