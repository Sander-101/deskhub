"""Only one companion at a time: a second one on the same lock gives up, and the
lock is free again once the first lets go (as restart does) or exits.

    uv run python tests/test_single_instance.py
"""
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from deskhub import __main__ as m  # noqa: E402

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


def other_gets_it(lock: pathlib.Path) -> bool:
    """Ask a separate process, as a second companion would."""
    code = ("import pathlib, sys; sys.path.insert(0, sys.argv[1]); from deskhub import __main__ as m; "
            "print(m.single_instance(pathlib.Path(sys.argv[2])))")
    r = subprocess.run([sys.executable, "-c", code, str(pathlib.Path(__file__).resolve().parent.parent), str(lock)],
                       capture_output=True, text=True, timeout=30)
    return r.stdout.strip() == "True"


if sys.platform != "win32":
    with tempfile.TemporaryDirectory() as d:
        lock = pathlib.Path(d) / "sub" / "companion.lock"
        check(other_gets_it(lock), "free lock is taken")
        check(m.single_instance(lock), "first companion gets the lock")
        check(lock.read_text().strip().isdigit(), "lock names the process")
        check(not other_gets_it(lock), "second companion is refused")
        m.release_instance()
        check(other_gets_it(lock), "lock free after release")
else:
    print("(Windows: the named mutex isn't tested here)")

print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
