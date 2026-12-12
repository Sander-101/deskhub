"""Antigravity 4-pool live quota parser, multi-surface transcript reader, and provider pick.

    uv run python tests/test_antigravity.py
"""
import datetime as dt
import json
import os
import pathlib
import shutil
import tempfile
import time
import tomllib

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


root = pathlib.Path(tempfile.mkdtemp())
os.environ["ANTIGRAVITY_HOME"] = str(root)

from deskhub.__main__ import pick_ai
from deskhub.antigravity_live import AntigravityLive, parse_usage_json, plain_env, read_status_file
from deskhub.antigravity_usage import AntigravityUsage, _model_name, antigravity_installed, antigravity_roots
from deskhub.configurator import actions, model

check(_model_name("gemini-4-neon-medium") == "Gemini 4 Neon", _model_name("gemini-4-neon-medium"))
check(_model_name("gemini-3-pro-high") == "Gemini 3 Pro", _model_name("gemini-3-pro-high"))
check(_model_name("claude-sonnet-4-5") == "Claude Sonnet", _model_name("claude-sonnet-4-5"))
check(_model_name("gpt-oss-120b-medium") == "GPT-oss 120B", _model_name("gpt-oss-120b-medium"))
check(_model_name("") == "Other", _model_name(""))
check(len(_model_name("gemini-2.5-flash-extra-long-name")) <= 15, "name length")
check("ANTIGRAVITY_CSRF_TOKEN" not in plain_env({"ANTIGRAVITY_CSRF_TOKEN": "secret", "PATH": "x"}), "plain_env strips AGY vars")

now = dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def resp(step, t, m, inp, out, cr=0, status="DONE"):
    return json.dumps({
        "step_index": step,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "status": status,
        "created_at": iso(t),
        "model": m,
        "input_tokens": inp,
        "cache_read_tokens": cr,
        "output_tokens": out,
    })


# 1. Parse `agy --print /usage --output-format json` with all 4 pools.
usage_payload = {
    "command": {
        "data": {
            "groups": [
                {
                    "id": "gemini",
                    "name": "Gemini Models",
                    "buckets": [
                        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.784, "reset_time": iso(now + dt.timedelta(hours=2))},
                        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.912, "reset_time": iso(now + dt.timedelta(days=4))},
                    ],
                },
                {
                    "id": "3p",
                    "name": "Claude & GPT Models",
                    "buckets": [
                        {"id": "3p-5h", "window": "5h", "remaining_fraction": 0.62, "reset_time": iso(now + dt.timedelta(hours=2))},
                        {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.85, "reset_time": iso(now + dt.timedelta(days=4))},
                        {"id": "expired", "window": "5h", "remaining_fraction": 0.1, "reset_time": iso(now - dt.timedelta(minutes=5))},
                    ],
                },
            ]
        }
    }
}
lim = parse_usage_json(usage_payload)
check(lim["remaining"] is True, f"remaining flag: {lim}")
check(lim["five_hour"]["pct"] == 62.0, f"tightest 5h: {lim['five_hour']}")
check(lim["seven_day"]["pct"] == 85.0, f"tightest 7d: {lim['seven_day']}")
check([p["name"] for p in lim["pools_5h"]] == ["Gemini", "Claude/GPT"], f"pools_5h order: {lim['pools_5h']}")
check([p["pct"] for p in lim["pools_5h"]] == [78.4, 62.0], f"pools_5h pcts: {lim['pools_5h']}")
check([p["pct"] for p in lim["pools_7d"]] == [91.2, 85.0], f"pools_7d pcts: {lim['pools_7d']}")

# 2. Multi-surface transcripts across antigravity/, antigravity-ide/, and antigravity-cli/.
app_logs = root / "antigravity" / "brain" / "conv-app" / ".system_generated" / "logs"
ide_logs = root / "antigravity-ide" / "brain" / "conv-ide" / ".system_generated" / "logs"
cli_logs = root / "antigravity-cli" / "brain" / "conv-cli" / ".system_generated" / "logs"
for d in (app_logs, ide_logs, cli_logs):
    d.mkdir(parents=True)

check(antigravity_installed() and len(antigravity_roots()) == 3, f"3 surfaces found: {antigravity_roots()}")

f_app = app_logs / "transcript.jsonl"
f_app.write_text("\n".join([
    resp(1, now - dt.timedelta(days=1), "gemini-3-pro-high", 1500, 500),
    resp(2, now - dt.timedelta(minutes=40), "gemini-4-neon-medium", 2000, 300, cr=700),
    resp(3, now - dt.timedelta(minutes=30), "gemini-4-neon-medium", 900, 100, status="RUNNING"),
]) + "\n", encoding="utf-8")

(ide_logs / "transcript.jsonl").write_text(
    resp(1, now - dt.timedelta(minutes=25), "claude-sonnet-4-5", 600, 100) + "\n", encoding="utf-8")
(cli_logs / "transcript.jsonl").write_text(
    resp(1, now - dt.timedelta(minutes=15), "gpt-oss-120b-medium", 400, 100) + "\n", encoding="utf-8")

fake_bin = root / "fake_agy.exe"
fake_bin.write_text("stub", encoding="utf-8")
live = AntigravityLive(agy_path=str(fake_bin), runner=lambda _: (lim, ""), status_file=root / "no_status.json",
                      background=False)
usage = AntigravityUsage(live=live, status_file=root / "no_status.json")
s = usage.snapshot()
check(s["last_hour"] == 3000 + 700 + 500, f"all 3 surfaces summed: {s['last_hour']}")
check(s["days"][-2] == 2000, f"yesterday: {s['days']}")
check(len(s["models"]) == 3, f"3 models: {s['models']}")
check(len(s["limits"]["pools_5h"]) == 2 and len(s["limits"]["pools_7d"]) == 2, f"live 4 pools attached: {s['limits']}")

# In-place RUNNING -> DONE update picked up cleanly.
f_app.write_text(f_app.read_text(encoding="utf-8").replace('"status": "RUNNING"', '"status": "DONE"'), encoding="utf-8")
check(usage.snapshot()["last_hour"] == 3000 + 700 + 500 + 1000, "in-place RUNNING->DONE")

# Appended lines are read incrementally; odd lines never crash the snapshot.
base_hour = 3000 + 700 + 500 + 1000
with f_app.open("a", encoding="utf-8") as f:
    f.write(resp(4, now - dt.timedelta(minutes=5), "gemini-4-neon-medium", 100, 10) + "\n")
    f.write('["PLANNER_RESPONSE"]\n')  # valid JSON, not an object
    f.write(json.dumps({"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                        "created_at": iso(now), "model": "x", "input_tokens": 5,
                        "output_tokens": "lots"}) + "\n")  # bad token field: skipped
    naive = (now - dt.timedelta(minutes=4)).replace(tzinfo=None).isoformat()
    f.write(json.dumps({"step_index": 6, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                        "created_at": naive, "model": "gemini-4-neon-medium", "input_tokens": 40,
                        "output_tokens": 2}) + "\n")  # no timezone: read as UTC
    f.write(resp(7, now, "gemini-4-neon-medium", 9999, 1)[:-5])  # half-written, no newline yet
s2 = usage.snapshot()
check(s2["last_hour"] == base_hour + 110 + 42, f"appended lines counted, bad ones skipped: {s2['last_hour']}")
with f_app.open("a", encoding="utf-8") as f:
    f.write(resp(7, now, "gemini-4-neon-medium", 9999, 1)[-5:] + "\n")  # rest of the line
check(usage.snapshot()["last_hour"] == base_hour + 110 + 42 + 10000, "half-written line picked up when finished")

# A rewrite earlier in the file that makes it longer is noticed and the file re-read.
txt = f_app.read_text(encoding="utf-8").replace('"input_tokens": 2000', '"input_tokens": 20000', 1)
f_app.write_text(txt, encoding="utf-8")
usage.snapshot()
check(any(e[2] == 20000 + 300 + 700 for t in usage._files.values() for e in t.entries()),
      "in-place rewrite before the read offset re-parses the file")

# The live fetch runs on its own thread: get() doesn't wait for a slow `agy`.
import threading  # noqa: E402
gate = threading.Event()
slow = AntigravityLive(agy_path=str(fake_bin), runner=lambda _: (gate.wait(5), (lim, ""))[1],
                       status_file=root / "no_status.json")
t0 = time.monotonic()
first = slow.get(active=True)
check(first == {} and time.monotonic() - t0 < 1, "get() returns at once while agy runs")
gate.set()
slow._worker.join(5)
check(slow.get(active=True).get("pools_5h") == lim["pools_5h"], "background result used on the next get()")

# A timed-out agy is killed with its children, so a grandchild holding the pipes can't hang us.
import subprocess  # noqa: E402
import sys  # noqa: E402
from deskhub.antigravity_live import _run_killable  # noqa: E402
spawner = ("import subprocess, sys, time; "
           "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); time.sleep(30)")
t0 = time.monotonic()
try:
    _run_killable([sys.executable, "-c", spawner], timeout=1)
    check(False, "timeout not raised")
except subprocess.TimeoutExpired:
    pass
check(time.monotonic() - t0 < 15, f"timed-out agy tree killed promptly ({time.monotonic() - t0:.1f}s)")

# The poll turns off agy's self-update check: its detached updater opens a console window.
from deskhub.antigravity_live import poll_env  # noqa: E402
check(poll_env({"AGY_CLI_DISABLE_AUTO_UPDATE": "false", "PATH": "x"})
      == {"AGY_CLI_DISABLE_AUTO_UPDATE": "true", "PATH": "x"}, "poll_env turns the update check off")
seen = _run_killable([sys.executable, "-c",
                      "import os; print(os.environ.get('AGY_CLI_DISABLE_AUTO_UPDATE'))"], timeout=30)
check(seen.stdout.strip() == "true", f"the agy child gets the update switch: {seen.stdout!r}")

# Parser edge cases.
check(plain_env({"ANTIGRAVITY_HOME": "D:/g", "ANTIGRAVITY_CSRF_TOKEN": "x"}) == {"ANTIGRAVITY_HOME": "D:/g"},
      "plain_env keeps the data-folder override")
t_now = time.time()
in2h, in3d = t_now + 2 * 3600, t_now + 3 * 86400
ms = parse_usage_json({"buckets": [{"id": "gemini", "window": "5h", "remaining_fraction": 0.5,
                                    "reset_time": in2h * 1000}]}, t_now)
check(abs(ms["five_hour"]["reset"] - in2h) < 2, f"millisecond reset read as seconds/1000: {ms}")
check(parse_usage_json({"updated": "soon", "buckets": [{"id": "gemini-5h", "remaining_fraction": 1.0,
                                                         "reset_time": iso(now + dt.timedelta(hours=1))}]})
      .get("five_hour", {}).get("pct") == 100.0, "non-numeric 'updated' doesn't crash")
# Unhinted buckets: the window length decides when given; else a sooner reset counts as
# 5-hour only when the pool has no 5-hour bucket already.
by_len = parse_usage_json({"buckets": [{"id": "gemini-a", "remaining_fraction": 0.3, "reset_time": in2h,
                                        "window_seconds": 7 * 86400}]}, t_now)
check("seven_day" in by_len and "five_hour" not in by_len, f"window length says weekly: {by_len}")
two = parse_usage_json({"buckets": [
    {"id": "gemini-5h", "remaining_fraction": 0.9, "reset_time": in2h},
    {"id": "gemini-other", "remaining_fraction": 0.4, "reset_time": in2h + 600},
]}, t_now)
check(two["five_hour"]["pct"] == 90.0 and two["seven_day"]["pct"] == 40.0,
      f"weekly bucket in its last hours isn't mixed into 5h: {two}")
far = parse_usage_json({"buckets": [{"id": "gemini-x", "remaining_fraction": 0.7, "reset_time": in3d}]}, t_now)
check("seven_day" in far, f"reset days away is weekly: {far}")
# A bucket with no reset time (window not started) is kept with reset 0 while recent.
fresh = parse_usage_json({"buckets": [{"id": "gemini-5h", "remaining_fraction": 1.0}]}, t_now)
check(fresh.get("pools_5h") == [{"name": "Gemini", "pct": 100.0, "reset": 0}], f"no-reset bucket kept: {fresh}")
nr = AntigravityLive(agy_path=str(fake_bin), runner=lambda _: (fresh, ""), status_file=root / "no_status.json",
                     background=False)
check(nr.get(active=True).get("five_hour", {}).get("reset") == 0, "no-reset reading served while recent")
nr._last = {**fresh, "updated": int(t_now - 3600)}
check(not nr._fresh(), "no-reset reading dropped once old")

# 3. Provider pick & configurator model.
claude = {"type": "claude", "last_active": 100, "limits": {}}
codex = {"type": "codex", "last_active": 200, "limits": {}}
ag = {"type": "antigravity", "last_active": 300, "limits": lim}
check(pick_ai("auto", claude, codex, ag)["provider"] == "antigravity", "auto newest antigravity")
check(pick_ai("antigravity", claude, codex, ag)["provider"] == "antigravity", "forced antigravity")

base_toml = '[hub]\nhost = "deskhub.local"\n'
st = model.read(tomllib.loads(base_toml))
st["services"]["agent"] = "antigravity"
st["services"]["antigravity_home"] = str(root)
st["services"]["antigravity_live"] = True
check(not model.problems(st), f"model problems: {model.problems(st)}")
out_toml, changed = model.apply(base_toml, st)
parsed = tomllib.loads(out_toml)
check("services" in changed and parsed["ai"]["agent"] == "antigravity" and parsed["antigravity"]["home"] == str(root),
      f"saved config: {parsed}")
res = actions.antigravity_check(root / "config.toml", {"home": str(root)})
check(res["antigravity"]["transcripts"] == 3 and len(res["antigravity"]["surfaces"]) == 3, f"probe: {res}")

# 4. Status file written by the settings-page check reads back (it holds parsed limits).
_now = time.time()
saved = {"remaining": True, "updated": int(_now),
         "five_hour": {"pct": 40, "reset": _now + 3600},
         "seven_day": {"pct": 80, "reset": _now - 10},
         "pools_5h": [{"name": "Gemini", "pct": 40, "reset": _now + 3600},
                      {"name": "Claude/GPT", "pct": 90, "reset": _now - 10}],
         "pools_7d": [{"name": "Gemini", "pct": 80, "reset": _now - 10}]}
sf = root / "antigravity_status.json"
sf.write_text(json.dumps(saved), encoding="utf-8")
back = read_status_file(sf)
check(back.get("five_hour", {}).get("pct") == 40 and [p["name"] for p in back.get("pools_5h", [])] == ["Gemini"],
      f"status file round-trip keeps live 5h pools: {back}")
check("seven_day" not in back and "pools_7d" not in back, f"expired 7d dropped: {back}")
sf.write_text(json.dumps({**saved, "five_hour": {"pct": 1, "reset": _now - 1}, "pools_5h": []}), encoding="utf-8")
check(read_status_file(sf) == {}, "all-expired status file reads as empty")

shutil.rmtree(root)
print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
