"""Token counts of another machine's sessions, added to this PC's on the AI page."""
import datetime as dt
import io
import json
import pathlib
import sys
import tempfile
import time
from contextlib import redirect_stdout

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import deskhub.claude_usage as cu
from deskhub import remote_sessions as rs
from deskhub import session_stream as ss
from deskhub.claude_usage import ClaudeUsage

cu.STATUS_FILE = pathlib.Path(tempfile.gettempdir()) / "deskhub-no-such-status.json"


def _write(root, rows, name="s"):
    """rows: (seconds ago, model, input, output, cache_create, cache_read)"""
    (root / "p").mkdir(parents=True, exist_ok=True)
    with open(root / "p" / f"{name}.jsonl", "w", encoding="utf-8") as f:
        for i, (ago, model, inp, out, cc, cr) in enumerate(rows):
            ts = dt.datetime.fromtimestamp(time.time() - ago, dt.timezone.utc).isoformat()
            f.write(json.dumps({"type": "assistant", "timestamp": ts, "requestId": f"{name}{i}",
                                "message": {"id": f"{name}{i}", "model": model, "content": "hunter2",
                                            "usage": {"input_tokens": inp, "output_tokens": out,
                                                      "cache_creation_input_tokens": cc,
                                                      "cache_read_input_tokens": cr}}}) + "\n")


ROWS = [(3 * 86400, "claude-opus-5-6", 1, 2, 3, 4), (20, "claude-opus-5-6", 10, 20, 30, 40),
        (10, "claude-opus-5-6", 1, 1, 1, 1), (5, "claude-haiku-5-5", 5, 5, 5, 5)]


def test_the_same_numbers_as_if_it_were_local():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        a, b = pathlib.Path(a), pathlib.Path(b)
        _write(a, ROWS)
        there, here = ClaudeUsage(root=a), ClaudeUsage(root=b)
        assert here.snapshot()["today"]["tokens"] == 0
        rows = json.loads(json.dumps(there.usage_rows()))   # over the wire
        here.set_remote("labor", rows)
        want, got = there.snapshot(), here.snapshot()
        assert want["today"]["tokens"] > 0
        assert got == want, (got, want)


def test_added_to_the_local_ones_and_replaced_not_repeated():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        a, b = pathlib.Path(a), pathlib.Path(b)
        _write(a, [(5, "claude-opus-5-6", 100, 0, 0, 0)])
        _write(b, [(5, "claude-opus-5-6", 7, 0, 0, 0)], "local")
        here = ClaudeUsage(root=b)
        for _ in range(3):
            here.set_remote("labor", ClaudeUsage(root=a).usage_rows())
            got = here.snapshot()
        assert got["last_hour"] == 107 and got["block"]["tokens"] == 107 and got["block"]["messages"] == 2


def test_rows_are_summed_and_hold_only_counts():
    with tempfile.TemporaryDirectory() as a:
        a = pathlib.Path(a)
        _write(a, [(0, "claude-opus-5-6", 1, 1, 1, 1)] * 200)
        rows = ClaudeUsage(root=a).usage_rows()
        assert len(rows) <= 2 and sum(r[-1] for r in rows) == 200, rows
        assert "hunter2" not in json.dumps(rows)


def test_broken_rows_are_skipped():
    with tempfile.TemporaryDirectory() as b:
        here = ClaudeUsage(root=pathlib.Path(b))
        for bad in (None, {"a": 1}, [None, 3, ["x"], [time.time(), "Opus", "?", 1, 1, 1, 1], [1e99, "Opus", 1, 1, 1, 1, 1]]):
            here.set_remote("labor", bad)
            assert here.snapshot()["last_hour"] == 0
        here.set_remote("labor", [[1, 2], [int(time.time()), "Opus", 1, 1, 1, 1, 1]])
        assert here.snapshot()["last_hour"] == 4


def test_stream_sends_states_first_then_usage_when_it_changes():
    class Usage:
        n = 0

        def usage_rows(self):
            Usage.n += 1
            return [[1, "Opus", 1, 1, 1, 1, 1]]


    ticks = []

    def sleep(_):
        ticks.append(1)
        if len(ticks) == 3:
            raise KeyboardInterrupt

    old = ss.ClaudeUsage, ss.USAGE_S, ss.time.sleep, ss.snapshot
    ss.ClaudeUsage, ss.USAGE_S, ss.snapshot = Usage, -1, lambda: {"s1": {"state": "idle"}}
    ss.time.sleep = sleep
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            ss.main()
    finally:
        ss.ClaudeUsage, ss.USAGE_S, ss.time.sleep, ss.snapshot = old
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert Usage.n == 3 and len(lines) == 2, lines
    assert "_usage" not in lines[0] and lines[1]["_usage"] and "s1" in lines[1]


def test_usage_is_no_session_and_reaches_the_counter():
    with tempfile.TemporaryDirectory() as tmp:
        root, got = pathlib.Path(tmp), []
        state = {"state": "idle", "cwd": "/home/claude/labor", "updated": time.time()}
        line = json.dumps({"s1": state, "_usage": [[1, "Opus", 1, 1, 1, 1, 1]]})
        r = rs.RemoteSessions({"name": "labor", "host": "h"}, root, on_usage=lambda n, u: got.append((n, u)))
        r.command = lambda: [sys.executable, "-c", f"print({line!r})"]
        r.run_once()
        assert got == [("labor", [[1, "Opus", 1, 1, 1, 1, 1]])]
        assert [p.name for p in root.glob("*.json")] == ["labor__s1.json"]
        rs.mirror("labor", json.loads(line), root)   # an older companion: ignored
        assert [p.name for p in root.glob("*.json")] == ["labor__s1.json"]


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
