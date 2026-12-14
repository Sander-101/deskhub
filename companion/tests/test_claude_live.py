"""Live Claude limits: an expired sign-in gets Claude Code to renew it, at most
every 10 minutes, and a renewed token is used straight away. No network."""
import json
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import httpx
from deskhub import claude_live

problems = []


def check(ok, what):
    print(("ok  " if ok else "BAD ") + what)
    if not ok:
        problems.append(what)


class Resp:
    status_code = 200

    def json(self):
        return {"five_hour": {"utilization": 42.0, "resets_at": "2099-01-01T00:00:00+00:00"},
                "seven_day": {"utilization": 17.0, "resets_at": "2099-01-02T00:00:00+00:00"}}


sent = []
httpx.get = lambda url, **kw: sent.append(kw["headers"]["Authorization"]) or Resp()

with tempfile.TemporaryDirectory() as d:
    creds = pathlib.Path(d) / ".credentials.json"

    def write(token, expires_in):
        creds.write_text(json.dumps({"claudeAiOauth": {
            "accessToken": token, "expiresAt": int((time.time() + expires_in) * 1000)}}), encoding="utf-8")

    # Expired, and the renew works: the new token is used at once.
    write("old", -3600)
    calls = []

    def renew():
        calls.append(1)
        write("new", 8 * 3600)
        return True

    live = claude_live.LiveLimits(creds, renew=renew)
    got = live.get(active=True)
    check(calls == [1], "an expired sign-in asks Claude Code to renew it")
    check(sent == ["Bearer new"], f"the renewed token is used: {sent}")
    check(got.get("five_hour", {}).get("pct") == 42.0 and got.get("seven_day", {}).get("pct") == 17.0,
          f"limits read: {got}")

    # Expired, and the renew doesn't help: no request, and no second try for 10 minutes.
    write("old", -3600)
    sent.clear()
    calls.clear()
    live = claude_live.LiveLimits(creds, renew=lambda: calls.append(1) or True)
    live.get(active=True)
    live._next = 0   # poll again right away
    live.get(active=True)
    check(calls == [1], f"renew tried once per 10 minutes, not every poll: {len(calls)}")
    check(sent == [], "an expired token is never sent")

    # A token that's still good needs no renew.
    write("good", 3600)
    calls.clear()
    claude_live.LiveLimits(creds, renew=lambda: calls.append(1) or True).get(active=True)
    check(calls == [], "a valid sign-in isn't renewed")

    # Signed out (Claude Code blanks the tokens when a sign-in runs out): the board is told.
    from deskhub.claude_usage import ClaudeUsage
    import deskhub.claude_usage as cu
    cu.STATUS_FILE = pathlib.Path(d) / "none.json"
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "", "refreshToken": "", "expiresAt": 0}}),
                     encoding="utf-8")
    sent.clear()
    live = claude_live.LiveLimits(creds, renew=lambda: True)
    usage = ClaudeUsage(root=pathlib.Path(d) / "projects", live=live)
    got = usage.snapshot()["limits"]
    check(got == {"signin": True} and sent == [], f"signed out: the board is told to sign in: {got}")
    write("back", 3600)
    live._next = 0
    got = usage.snapshot()["limits"]
    check("signin" not in got and got.get("five_hour", {}).get("pct") == 42.0,
          f"signed in again: limits return without a restart: {got}")

check(claude_live.renew_signin(None) is False, "no claude CLI: nothing to run")

env = claude_live.plain_env({"PATH": "x", "CLAUDECODE": "1", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH": "1",
                             "ANTHROPIC_BASE_URL": "u", "CLAUDE_AGENT_SDK_VERSION": "1", "CLAUDE_CONFIG_DIR": "c"})
check(env == {"PATH": "x", "CLAUDE_CONFIG_DIR": "c"},
      f"renew runs without a parent Claude Code session's variables: {sorted(env)}")

print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
