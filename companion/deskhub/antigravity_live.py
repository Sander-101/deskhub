"""Live Google Antigravity remaining-quota polling via the `agy` CLI.

Runs `agy --print "/usage" --output-format json` (every minute while Antigravity
is in use, every 5 minutes when idle) to fetch server-side remaining quota
fractions across all 4 Antigravity pools:
  - Gemini 5-hour (`gemini-5h`) and Gemini Weekly (`gemini-weekly`)
  - Claude / ChatGPT 5-hour (`3p-5h`) and Weekly (`3p-weekly`)

This command queries Google's quota backend directly and uses zero tokens.
Because Google AI quota is account-wide, it stays accurate even when you work
exclusively in Antigravity 2.0 or Antigravity IDE, as long as `agy` is installed
and signed into the same Google account.
"""
import datetime as dt
import json
import logging
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import threading
import time

log = logging.getLogger(__name__)

STATUS_FILE = pathlib.Path.home() / ".deskhub" / "antigravity_status.json"


def _safe_is_file(p: pathlib.Path) -> bool:
    try:
        return p.is_file()
    except OSError:
        return False


def find_agy(configured: str = "") -> str | None:
    """Locate the `agy` CLI binary: configured path, PATH, or standard install dirs."""
    if configured and configured.strip():
        p = pathlib.Path(configured.strip()).expanduser()
        if _safe_is_file(p):
            return str(p)
    found = shutil.which("agy")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA")
    candidates = []
    if local_app:
        candidates.append(pathlib.Path(local_app) / "agy" / "bin" / "agy.exe")
    home = pathlib.Path.home()
    candidates += [
        home / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
        home / ".local" / "bin" / "agy.exe",
        home / ".local" / "bin" / "agy",
        home / ".agy" / "bin" / "agy.exe",
        home / ".agy" / "bin" / "agy",
    ]
    for c in candidates:
        if _safe_is_file(c):
            return str(c)
    return None


def plain_env(env=None) -> dict:
    """Environment without inherited parent Antigravity session variables. *_HOME is kept:
    it picks the user's data folder, and `agy` must read the same profile we do."""
    out = dict(os.environ if env is None else env)
    for k in list(out):
        u = k.upper()
        if u.startswith(("ANTIGRAVITY_", "AGY_")) and not u.endswith("_HOME"):
            del out[k]
    return out


def poll_env(env=None) -> dict:
    """plain_env() with `agy`'s self-update check turned off for this call.

    About every 15 minutes `agy` starts a detached `agy --bg-updater`, which runs
    `agy --version` in a console of its own. Where Windows Terminal is the default
    terminal that console is a visible window, and CREATE_NO_WINDOW on our own child
    doesn't reach it. `agy` still updates itself whenever the user runs it."""
    out = plain_env(env)
    out["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"  # "1" is not accepted
    return out


# A pool with no reset time (untouched, at 100%) is sent with reset 0 and trusted
# only while the reading is this recent.
NO_RESET_MAX_AGE = 15 * 60


def _parse_reset(val, now: float) -> int | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 1_000_000_000:
        # Epoch milliseconds are a thousand times larger than any epoch seconds we'll see.
        return int(val / 1000) if val > 1_000_000_000_000 else int(val)
    if isinstance(val, str) and val.strip():
        try:
            return int(dt.datetime.fromisoformat(val.strip().replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def _extract_pct_reset(b: dict, now: float) -> tuple[float, int] | None:
    if not isinstance(b, dict):
        return None
    pct = b.get("remaining_percentage")
    if not isinstance(pct, (int, float)) and isinstance(b.get("remaining_fraction"), (int, float)):
        pct = float(b["remaining_fraction"]) * 100.0
    if not isinstance(pct, (int, float)) and isinstance(b.get("remainingFraction"), (int, float)):
        pct = float(b["remainingFraction"]) * 100.0
    if not isinstance(pct, (int, float)) and isinstance(b.get("used_percentage"), (int, float)):
        pct = 100.0 - float(b["used_percentage"])
    if not isinstance(pct, (int, float)):
        return None

    reset = _parse_reset(b.get("reset_time") or b.get("resetTime") or b.get("resets_at"), now)
    if reset is None and isinstance(b.get("reset_in_seconds"), (int, float)):
        reset = int(now + float(b["reset_in_seconds"]))
    if reset is None:
        reset = 0  # not reported: the window hasn't started
    elif reset <= time.time():
        return None
    return round(max(0.0, min(100.0, float(pct))), 1), reset


def _pool_label(group_hint: str, bucket_id: str) -> str:
    combined = f"{group_hint} {bucket_id}".lower()
    if any(k in combined for k in ("3p", "third", "claude", "gpt", "openai", "anthropic", "oss")):
        return "Claude/GPT"
    return "Gemini"


def _window_seconds(b) -> float | None:
    if not isinstance(b, dict):
        return None
    for key, scale in (("window_seconds", 1), ("duration_seconds", 1), ("window_minutes", 60),
                       ("window_hours", 3600), ("duration", 1)):
        v = b.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return float(v) * scale
    return None


def _window_slot(window_hint: str, bucket_id: str, b) -> str | None:
    """'5h' or '7d' when the bucket says which window it is, else None."""
    w = f"{window_hint} {bucket_id}".lower()
    if any(k in w for k in ("5h", "five_hour", "5_hour", "5-hour", "rolling", "short")):
        return "5h"
    if any(k in w for k in ("week", "7d", "seven_day", "7-day")):
        return "7d"
    secs = _window_seconds(b)
    if secs is not None:
        return "5h" if secs <= 6 * 3600 else "7d"
    return None


def parse_usage_json(data: dict, updated: float | None = None) -> dict:
    """Parse `agy --print /usage --output-format json` (or statusline JSON) into:
    {
      'remaining': True,
      'updated': <epoch>,
      'five_hour': {'pct': <min 5h>, 'reset': ...},
      'seven_day': {'pct': <min 7d>, 'reset': ...},
      'pools_5h': [{'name': 'Gemini', 'pct': ..., 'reset': ...}, {'name': 'Claude/GPT', ...}],
      'pools_7d': [{'name': 'Gemini', 'pct': ..., 'reset': ...}, {'name': 'Claude/GPT', ...}],
    }
    """
    if not isinstance(data, dict):
        return {}
    now = updated
    if now is None:
        try:
            now = float(data.get("updated") or time.time())
        except (TypeError, ValueError):
            now = time.time()
    # (label, slot or None, pct, reset); slot None = the bucket didn't say which window.
    found: list[tuple[str, str | None, float, int]] = []

    def add(ghint: str, bid: str, whint: str, b):
        got = _extract_pct_reset(b, now)
        if got:
            found.append((_pool_label(ghint, bid), _window_slot(whint, bid, b), got[0], got[1]))

    # 1. `agy --print "/usage" --output-format json`: command.data.groups[].buckets[]
    cmd_data = ((data.get("command") or {}).get("data") if isinstance(data.get("command"), dict) else None) or data.get("data") or data
    groups = cmd_data.get("groups") if isinstance(cmd_data, dict) else None
    if isinstance(groups, list):
        for g in groups:
            if not isinstance(g, dict):
                continue
            ghint = " ".join(str(g.get(k) or "") for k in ("id", "name", "title", "label"))
            buckets = g.get("buckets")
            if isinstance(buckets, list):
                for b in buckets:
                    if isinstance(b, dict):
                        add(ghint, str(b.get("id") or b.get("name") or ""),
                            str(b.get("window") or b.get("type") or ""), b)

    # 2. Top-level buckets list fallback
    if isinstance(cmd_data, dict) and isinstance(cmd_data.get("buckets"), list):
        for b in cmd_data["buckets"]:
            if isinstance(b, dict):
                add("", str(b.get("id") or b.get("name") or ""),
                    str(b.get("window") or b.get("type") or ""), b)

    # 3. `agy` statusline `quota` dict: {"gemini-5h": {"remaining_fraction": ...}, ...}
    quota = data.get("quota")
    if isinstance(quota, dict):
        for bid, b in quota.items():
            if isinstance(b, dict):
                add("", str(bid), str(b.get("window") or ""), b)

    # (slot, label) -> {"name": label, "pct": pct, "reset": reset}
    pools: dict[tuple[str, str], dict] = {}

    def record(label: str, slot: str, pct: float, reset: int):
        key = (slot, label)
        prev = pools.get(key)
        if prev is None or pct < prev["pct"]:
            pools[key] = {"name": label, "pct": pct, "reset": reset}

    for label, slot, pct, reset in found:
        if slot:
            record(label, slot, pct, reset)
    # Buckets that didn't name their window. One resetting more than 6h out must be weekly.
    # A sooner (or unknown) reset is ambiguous: a weekly bucket in its last hours looks
    # like a 5-hour one, so it's only taken as 5-hour when the pool has no 5-hour bucket yet.
    for label, slot, pct, reset in found:
        if slot:
            continue
        if reset and reset - now > 6 * 3600:
            record(label, "7d", pct, reset)
        else:
            record(label, "7d" if ("5h", label) in pools else "5h", pct, reset)

    if not pools:
        return {}

    order = ("Gemini", "Claude/GPT")
    pools_5h = [pools[("5h", name)] for name in order if ("5h", name) in pools]
    pools_7d = [pools[("7d", name)] for name in order if ("7d", name) in pools]

    out: dict = {"remaining": True, "updated": int(now)}
    if pools_5h:
        tight5 = min(pools_5h, key=lambda p: p["pct"])
        out["five_hour"] = {"pct": tight5["pct"], "reset": tight5["reset"]}
        out["pools_5h"] = pools_5h
    if pools_7d:
        tight7 = min(pools_7d, key=lambda p: p["pct"])
        out["seven_day"] = {"pct": tight7["pct"], "reset": tight7["reset"]}
        out["pools_7d"] = pools_7d
    return out


def _kill_tree(proc: subprocess.Popen):
    """Kill proc and its children. `agy` may be a .cmd or node shim, and killing only the
    direct child would leave a grandchild holding the output pipes open."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _run_killable(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    win = sys.platform == "win32"
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", env=poll_env(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if win else 0,
        start_new_session=not win)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass  # pipes still held somewhere; give up on them rather than hang
        raise
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


def fetch_agy_usage(agy_bin: str, timeout: float = 20.0) -> tuple[dict, str]:
    """Run `agy --print /usage --output-format json` once.
    Returns (parsed_limits, error_message)."""
    try:
        r = _run_killable([agy_bin, "--print", "/usage", "--output-format", "json"], timeout)
    except subprocess.TimeoutExpired:
        return {}, "`agy` timed out fetching quota"
    except (OSError, subprocess.SubprocessError) as e:
        return {}, f"couldn't run `agy`: {e}"

    raw = (r.stdout or "").strip()
    # Extract the JSON object/lines in case banners or warnings precede it.
    parsed = None
    for candidate in ([raw] + [line.strip() for line in reversed(raw.splitlines()) if line.strip().startswith("{")]):
        if not candidate:
            continue
        start = candidate.find("{")
        if start >= 0:
            try:
                parsed = json.loads(candidate[start:])
                break
            except ValueError:
                continue
    if parsed is None:
        detail = ((r.stderr or r.stdout or "").strip().splitlines() or [f"exit {r.returncode}"])[-1]
        return {}, f"`agy` did not return quota JSON ({detail}) — run `agy` once to sign in"

    limits = parse_usage_json(parsed, time.time())
    if not limits:
        return {}, "`agy` returned no active quota buckets — check that `agy` is signed in"
    return limits, ""


def read_status_file(path: pathlib.Path = STATUS_FILE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if any(k in data for k in ("five_hour", "seven_day", "pools_5h", "pools_7d")):
        # Already parsed (what the settings-page check saves): drop windows that have reset.
        return _unexpired(data)
    return parse_usage_json(data)


def _age(updated, now: float) -> float:
    if isinstance(updated, (int, float)) and not isinstance(updated, bool):
        return now - updated
    return float("inf")


def _reset_valid(reset, now: float, recent: bool) -> bool:
    """Reset still ahead, or not reported (0) on a recent reading."""
    if not isinstance(reset, (int, float)) or isinstance(reset, bool):
        return False
    return reset > now or (reset == 0 and recent)


def _unexpired(limits: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now

    recent = _age(limits.get("updated"), now) < NO_RESET_MAX_AGE

    def live(p) -> bool:
        return isinstance(p, dict) and _reset_valid(p.get("reset"), now, recent)

    upd = limits.get("updated")
    out: dict = {"remaining": True,
                 "updated": upd if isinstance(upd, (int, float)) and not isinstance(upd, bool) else 0}
    for slot, key in (("five_hour", "pools_5h"), ("seven_day", "pools_7d")):
        pools = [p for p in limits.get(key) or [] if live(p)]
        if pools:
            tight = min(pools, key=lambda p: p.get("pct", 100))
            out[slot] = {"pct": tight.get("pct", 100), "reset": tight["reset"]}
            out[key] = pools
        elif live(limits.get(slot)):
            out[slot] = limits[slot]
    if "five_hour" not in out and "seven_day" not in out:
        return {}
    return out


class AntigravityLive:
    """Polls `agy --print /usage --output-format json` every 60s when active, 300s idle.

    The call can take seconds, so by default it runs on its own thread and get() returns
    the latest result straight away; the Claude and Codex updates never wait on `agy`."""

    def __init__(self, agy_path: str = "", runner=None, status_file: pathlib.Path = STATUS_FILE,
                 background: bool = True):
        self.agy_path = agy_path
        self.status_file = status_file
        self._runner = runner  # optional (agy_bin) -> (limits, err) for tests
        self._background = background
        self._next = 0.0
        self._last: dict = {}
        self._state = ""
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def _note(self, state: str, msg: str):
        if state != self._state:
            self._state = state
            if msg:
                log.info("Antigravity live quota: %s", msg)

    def _fresh(self) -> bool:
        if not self._last:
            return False
        now = time.time()
        recent = _age(self._last.get("updated"), now) < NO_RESET_MAX_AGE
        return any(
            isinstance(self._last.get(k), dict) and _reset_valid(self._last[k].get("reset"), now, recent)
            for k in ("five_hour", "seven_day")
        )

    def _fetch(self):
        agy = find_agy(self.agy_path)
        if not agy:
            self._note("no_agy", "`agy` CLI not found; install `agy` for live remaining quota")
            return
        try:
            limits, err = (self._runner(agy) if self._runner else fetch_agy_usage(agy))
        except Exception as e:  # noqa: BLE001 - a bad reply must not kill the poller
            limits, err = {}, f"`agy` quota check failed: {e}"
        with self._lock:
            if limits:
                self._last = limits
                self._note("ok", "")
            else:
                self._note("err", err)

    def get(self, active: bool) -> dict:
        file_limits = read_status_file(self.status_file)
        now = time.time()
        with self._lock:
            busy = self._worker is not None and self._worker.is_alive()
            due = now >= self._next and not busy
            if due:
                self._next = now + (60 if active else 300)
        if due:
            if self._background:
                self._worker = threading.Thread(target=self._fetch, name="agy-usage", daemon=True)
                self._worker.start()
            else:
                self._fetch()
        with self._lock:
            best = self._last if self._fresh() else {}
        if file_limits and file_limits.get("updated", 0) >= best.get("updated", 0):
            return file_limits
        return best
