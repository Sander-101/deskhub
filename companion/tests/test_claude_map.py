"""The work map: hook_bridge records which station each step touched, claude_map
turns the latest session into the board's "map" message. Uses a temp dir only.

    uv run --no-sync python tests/test_claude_map.py
"""
import json
import pathlib
import shutil
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deskhub import hook_bridge as hb  # noqa: E402
from deskhub.claude_map import STATIONS, ClaudeMap, build_message  # noqa: E402

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


# ---- stations ---------------------------------------------------------------
for tool, want in [("Read", "files"), ("Edit", "files"), ("Grep", "files"), ("Bash", "shell"),
                   ("WebFetch", "network"), ("Agent", "agents"), ("Skill", "skills"),
                   ("TaskCreate", "tasks"), ("mcp__plugin_playwright__browser_click", "browser"),
                   ("mcp__memory__create_entities", "tools"), ("mcp__github__get_issue", "tools"),
                   ("SomethingNew", "tools")]:
    check(hb.station(tool) == want, f"station({tool}) = {hb.station(tool)}, want {want}")
check(hb.tool_label("mcp__github__get_issue") == "get_issue", "mcp label")
check(hb.tool_label("Bash") == "Bash", "built-in label")
check(set(hb.station(t) for t in ("Read", "Bash", "WebFetch", "Agent", "Skill", "TaskCreate", "x"))
      <= set(STATIONS), "stations known to the map")

# ---- the hook keeps events between runs ----------------------------------------
tmp = pathlib.Path(tempfile.mkdtemp())
hb.sessions_dir = lambda: tmp
base = {"session_id": "abc123", "cwd": "/home/x/Documents/deskhub"}
hb.record("UserPromptSubmit", base)
hb.record("PostToolUse", {**base, "tool_name": "Read", "tool_input": {"file_path": "/secret/path"}})
hb.record("PostToolUse", {**base, "tool_name": "Bash", "tool_input": {"command": "echo hunter2"}})
hb.record("PostToolUse", {**base, "tool_name": "Read"})
hb.record("Stop", base)
raw = (tmp / "abc123.json").read_text()
rec = json.loads(raw)
check([e["st"] for e in rec["events"]] == ["you", "files", "shell", "files", "model"], f"events {rec['events']}")
check(rec["counts"] == {"you": 1, "files": 2, "shell": 1, "model": 1}, f"counts {rec['counts']}")
check(rec["state"] == "idle", "Stop still marks the session idle")
check("hunter2" not in raw and "/secret/path" not in raw, "tool input is never stored")
for _ in range(20):
    hb.record("PostToolUse", {**base, "tool_name": "Grep"})
rec = json.loads((tmp / "abc123.json").read_text())
check(len(rec["events"]) == hb.MAP_EVENTS, f"events capped: {len(rec['events'])}")
check(rec["counts"]["files"] == 22, f"counts keep growing: {rec['counts']}")

# A failed step is kept, marked; the next success at that station clears the mark.
hb.record("PostToolUseFailure", {**base, "tool_name": "Bash", "error": "exit 1"})
rec = json.loads((tmp / "abc123.json").read_text())
check(rec["events"][-1].get("fail") is True and rec["events"][-1]["st"] == "shell", f"failure kept {rec['events'][-1]}")
check("exit 1" not in json.dumps(rec), "the error text isn't stored")
fmsg = build_message("abc123", rec)
check(fmsg["err"][STATIONS.index("shell")] is True and fmsg["log"][0].get("fail"), f"shell red {fmsg['err']}")
check(fmsg["err"][STATIONS.index("files")] is False, "files not red")
hb.record("PostToolUse", {**base, "tool_name": "Bash"})
rec = json.loads((tmp / "abc123.json").read_text())
check(build_message("abc123", rec)["err"][STATIONS.index("shell")] is False, "a success clears red")
for _ in range(20):
    hb.record("PostToolUse", {**base, "tool_name": "Grep"})

# ---- the message ----------------------------------------------------------------
m = ClaudeMap(root=tmp)
msg = m.poll()
check(msg and msg["active"] and msg["project"] == "deskhub", f"map msg {msg}")
check(len(msg["at"]) == len(STATIONS) and len(msg["count"]) == len(STATIONS), "one entry per station")
check(msg["count"][STATIONS.index("files")] == 42, f"files count {msg['count']}")
check(msg["at"][STATIONS.index("files")] >= int(time.time()) - 5, "files used just now")
check(len(msg["log"]) == 8 and msg["log"][0]["name"] == "Grep", f"log newest first {msg['log'][:2]}")
check(m.poll() is None, "unchanged: nothing new to send")
check(build_message(None, None) == {"type": "map", "active": False}, "no session")

# An old session isn't shown; the newest wins.
old = {"state": "idle", "updated": time.time() - 3 * 3600, "events": [], "counts": {}}
(tmp / "old.json").write_text(json.dumps(old))
check(m.latest()[0] == "abc123", "the stale session is skipped")
newer = {"state": "working", "updated": time.time() + 1, "project": "labor",
         "events": [{"st": "shell", "name": "Bash", "t": time.time()}, {"st": "bogus", "name": "x", "t": 1}],
         "counts": {"shell": 1, "bogus": 3}}
(tmp / "new.json").write_text(json.dumps(newer))
msg = m.poll()
check(msg["project"] == "labor" and msg["state"] == "working", f"newest session {msg}")
check(len(msg["log"]) == 1 and sum(msg["count"]) == 1, "unknown stations dropped")

# A busy session goes before one that finished later; an interrupted one doesn't stay on top.
def pick(**sessions):
    d = pathlib.Path(tempfile.mkdtemp())
    for name, (state, age, background) in sessions.items():
        (d / f"{name}.json").write_text(json.dumps(
            {"state": state, "updated": time.time() - age, "background": background}))
    got = ClaudeMap(root=d).latest()[0]
    shutil.rmtree(d, ignore_errors=True)
    return got


check(pick(busy=("working", 300, 0), done=("idle", 5, 0)) == "busy", "busy before finished")
check(pick(asks=("permission", 300, 0), done=("idle", 5, 0)) == "asks", "a question before finished")
check(pick(a=("working", 60, 0), b=("working", 5, 0)) == "b", "of two busy ones the newest")
check(pick(cut=("working", 1200, 0), done=("idle", 5, 0)) == "done", "interrupted: no steps for long")
check(pick(bg=("working", 3600, 1), done=("idle", 5, 0)) == "bg", "background work stays on the map")
check(pick(bg=("working", 3 * 3600, 1)) is None, "but not forever")

# ---- background work and the branch ---------------------------------------------
from deskhub.claude_alerts import ClaudeAlerts  # noqa: E402

bg = {**base, "session_id": "bg1"}
load = lambda: json.loads((tmp / "bg1.json").read_text())  # noqa: E731
for p in tmp.glob("*.json"):
    p.unlink()
hb.record("Stop", {**bg, "background_tasks": [{"id": "1", "type": "shell", "status": "running",
                                               "command": "node hunter2.js"}]})
check(load()["state"] == "working" and load()["background"] == 1, f"still working {load()}")
check("hunter2" not in json.dumps(load()), "the background command isn't stored")
hb.record("Notification", {**bg, "notification_type": "idle_prompt", "message": "Claude is waiting"})
check(load()["state"] == "working", "idle_prompt while background work runs isn't a question")
alerts = ClaudeAlerts(root=tmp, idle_after=0)
alerts.foreground_pid = lambda: 0
check(alerts._pick() is None and not (alerts.poll() or {}).get("id"), "no alert while it runs")
hb.record("Notification", {**bg, "notification_type": "permission_prompt", "message": "Claude needs you"})
check(load()["state"] == "permission", "a real question still shows")
hb.record("Stop", {**bg, "background_tasks": []})
check(load()["state"] == "idle" and load()["background"] == 0, "done when nothing runs")
check((alerts.poll() or {}).get("id") == "bg1", "and then it alerts")

repo = pathlib.Path(tempfile.mkdtemp())
(repo / ".git" / "worktrees" / "w").mkdir(parents=True)
(repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
(repo / ".git" / "worktrees" / "w" / "HEAD").write_text("ref: refs/heads/claude/fix-login\n")
(repo / "wt" / "sub").mkdir(parents=True)
(repo / "wt" / ".git").write_text(f"gitdir: {repo / '.git' / 'worktrees' / 'w'}\n")
check(hb.git_branch(str(repo)) == "main", "branch of a repo")
check(hb.git_branch(str(repo / "wt" / "sub")) == "claude/fix-login", "branch of a worktree, from a subfolder")
(repo / ".git" / "HEAD").write_text("0123abcd\n")
check(hb.git_branch(str(repo)) == "" and hb.git_branch("") == "", "no branch")
hb.record("Stop", {**bg, "cwd": str(repo / "wt")})
check(load()["branch"] == "claude/fix-login", "branch stored")
shutil.rmtree(repo, ignore_errors=True)

shutil.rmtree(tmp, ignore_errors=True)
print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
sys.exit(1 if problems else 0)
