"""Teise masina (LXC 122 labor) Claude Code'i seansid companioni seansikausta."""
import json
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from deskhub import remote_sessions as rs
from deskhub import session_stream as ss
from deskhub.claude_alerts import ClaudeAlerts
from deskhub.claude_map import build_message


def _state(state="permission", cwd="/home/claude/labor/.claude/worktrees/abc", age=0):
    return {"state": state, "cwd": cwd, "project": cwd.rsplit("/", 1)[-1], "message": "",
            "updated": time.time() - age, "pids": [123], "events": []}


def test_project_names():
    assert rs.project_name("labor", _state()) == "labor"
    assert rs.project_name("labor", _state(cwd="/home/claude/deskhub")) == "labor: deskhub"
    # The branch tells two sessions apart, unless it says nothing about the work.
    wt = "/home/claude/labor/.claude/worktrees/abc/planner"
    for branch, want in [("claude/klotsirong", "labor / klotsirong"), ("main", "labor"), ("", "labor"),
                         ("worktree-bridge-cse_01", "labor")]:
        assert rs.project_name("labor", {**_state(cwd=wt), "branch": branch}) == want


def test_mirror_adds_updates_and_removes():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "local.json").write_text(json.dumps(_state()))          # this PC's own session stays
        rs.mirror("labor", {"s1": _state(), "s2": _state("working")}, root)
        names = sorted(p.name for p in root.glob("*.json"))
        assert names == ["labor__s1.json", "labor__s2.json", "local.json"]
        d = json.loads((root / "labor__s1.json").read_text())
        assert d["pids"] == [] and d["host"] == "labor" and d["project"] == "labor"
        rs.mirror("labor", {"s2": _state("idle")}, root)
        assert sorted(p.name for p in root.glob("*.json")) == ["labor__s2.json", "local.json"]
        rs.mirror("labor", {"../x": _state()}, root)                    # no paths from the other side
        assert sorted(p.name for p in root.glob("*.json")) == ["local.json"]


def test_alert_from_remote_session():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rs.mirror("labor", {"s1": _state("permission")}, root)
        alerts = ClaudeAlerts(root=root)
        alerts.foreground_pid = lambda: 0
        msg = alerts.poll()
        assert msg["id"] == "labor__s1" and msg["kind"] == "permission" and msg["project"] == "labor"
        assert msg["remote"] is True


def test_map_centre_shows_the_device():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        rs.mirror("labor", {"s1": _state("working")}, root, device="LXC 122")
        d = json.loads((root / "labor__s1.json").read_text())
        assert build_message("s1", d)["device"] == "LXC 122"
        assert build_message("s1", _state("working"))["device"] == ""   # this PC: "CLAUDE"


def test_stream_snapshot_skips_old_and_broken():
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "new.json").write_text(json.dumps(_state()))
        (root / "old.json").write_text(json.dumps(_state(age=3 * 3600)))
        (root / "half.json").write_text("{")
        assert list(ss.snapshot(root)) == ["new"]


def test_ssh_command_uses_only_the_key():
    r = rs.RemoteSessions({"name": "labor", "host": "claude@192.168.1.48", "key": "~/.ssh/k"})
    cmd = r.command()
    assert cmd[0] == "ssh" and "BatchMode=yes" in cmd and "IdentitiesOnly=yes" in cmd
    assert cmd[-2] == "claude@192.168.1.48" and cmd[cmd.index("-i") + 1].endswith("/.ssh/k")
    assert rs.remotes({"claude": {"remote": [{"name": "labor", "host": "h"}, {"name": "x"}]}}) == \
        [{"name": "labor", "host": "h"}]


if __name__ == "__main__":
    import traceback

    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception:
                bad += 1
                print("FAIL", name)
                traceback.print_exc()
    print("\nOK" if not bad else f"\nPROBLEMS: {bad}")
    sys.exit(1 if bad else 0)
