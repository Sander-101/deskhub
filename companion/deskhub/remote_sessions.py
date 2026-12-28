"""Claude Code sessions on another machine on the board, next to this PC's own.

For Remote Control on a home server: Claude works there (from the phone, with the
PC off), and while the PC is on the board shows those sessions too.

config.toml:

    [[claude.remote]]
    name = "labor"                       # shown with the project
    host = "claude@192.168.1.48"         # ssh user@address
    key = "~/.ssh/deskhub_labor"         # a key that may only run session_stream.py

On that machine, hook_bridge.py keeps the session states (`deskhub-setup` style:
`python3 install_claude.py hooks`) and session_stream.py sends them. Its
~/.ssh/authorized_keys pins the key to that one command:

    restrict,command="python3 ~/.deskhub/session_stream.py" ssh-ed25519 AAAA... deskhub

This keeps one ssh connection open and copies each session into this PC's
~/.deskhub/claude_sessions/ as "<name>__<id>.json", so the Claude page, the work map
and the alerts read them like local ones. The token counts that come along go to
claude_usage.py, which adds them to this PC's. "Show on PC" can't bring a window of
another machine to the front, so those sessions have no process ids.
"""
import json
import logging
import os
import pathlib
import subprocess
import threading
import time

log = logging.getLogger(__name__)

ROOT = pathlib.Path.home() / ".deskhub" / "claude_sessions"
USAGE_KEY = "_usage"   # session_stream.py's token counts, next to the sessions
SEP = "__"   # the board keeps only letters, digits, - and _ of an alert's id


def remotes(cfg: dict) -> list[dict]:
    out = []
    for r in (cfg.get("claude") or {}).get("remote") or []:
        if isinstance(r, dict) and r.get("name") and r.get("host"):
            out.append(r)
    return out


def project_name(name: str, d: dict) -> str:
    """"labor / fix-login" for a session on the branch claude/fix-login in a worktree of
    the labor repo on the "labor" machine; "labor: deskhub" for another folder there.
    main, and the branch a new worktree starts on, say nothing about the work: left out."""
    cwd = str(d.get("cwd") or "")
    base = cwd.split("/.claude/worktrees/")[0].rstrip("/").rsplit("/", 1)[-1] if cwd else ""
    base = base or str(d.get("project") or "")
    label = name if not base or base == name else f"{name}: {base}"
    branch = str(d.get("branch") or "")
    if branch in ("", "main", "master") or branch.startswith("worktree-"):
        return label
    return f"{label} / {branch.rsplit('/', 1)[-1]}"


def mirror(name: str, snap: dict, root: pathlib.Path = ROOT, device: str = ""):
    """Make root's "<name>__*.json" files match the snapshot. device is what the work
    map shows in its centre for these sessions (default: the name)."""
    root.mkdir(parents=True, exist_ok=True)
    keep = set()
    for sid, d in snap.items():
        if not isinstance(d, dict) or not str(sid).replace("-", "").isalnum():
            continue
        d = dict(d, project=project_name(name, d), pids=[], host=name, device=device or name)
        path = root / f"{name}{SEP}{sid}.json"
        keep.add(path.name)
        text = json.dumps(d)
        try:
            if path.exists() and path.read_text(encoding="utf-8") == text:
                continue
        except OSError:
            pass
        tmp = path.with_suffix(".tmp")   # not *.json: readers never see half a file
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    for p in root.glob(f"{name}{SEP}*.json"):
        if p.name not in keep:
            p.unlink(missing_ok=True)


class RemoteSessions:
    """One thread per machine: ssh in, read snapshot lines, mirror them; reconnect
    with a growing pause when the link drops (the server reboots, the PC sleeps)."""

    def __init__(self, conf: dict, root: pathlib.Path = ROOT, on_usage=None):
        self.on_usage = on_usage   # (name, rows) -> None, e.g. ClaudeUsage.set_remote
        self.name = str(conf["name"])
        self.host = str(conf["host"])
        self.key = os.path.expanduser(str(conf.get("key") or ""))
        self.device = str(conf.get("device") or self.name)
        self.root = root
        self.connected = False

    def command(self) -> list[str]:
        cmd = ["ssh",
               "-o", "BatchMode=yes",                  # never ask for a password
               "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=15",         # notice a dead link within ~45 s
               "-o", "ServerAliveCountMax=3",
               "-o", "StrictHostKeyChecking=accept-new"]   # learn the host key once, then hold it
        if self.key:
            cmd += ["-i", self.key, "-o", "IdentitiesOnly=yes"]   # only this key, not the agent's
        # The key's authorized_keys line picks the command; this one is for a key without it.
        return cmd + [self.host, "python3 ~/.deskhub/session_stream.py"]

    def run_once(self):
        with subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, text=True) as p:
            for line in p.stdout:
                try:
                    snap = json.loads(line)
                except ValueError:
                    continue
                if not self.connected:
                    log.info("remote sessions: connected to %s (%s)", self.name, self.host)
                    self.connected = True
                if isinstance(snap, dict):
                    usage = snap.pop(USAGE_KEY, None)
                    if usage is not None and self.on_usage:
                        self.on_usage(self.name, usage)
                    mirror(self.name, snap, self.root, self.device)
            err = (p.stderr.read() or "").strip().splitlines()
        if err:
            log.warning("remote sessions %s: %s", self.name, err[-1])

    def loop(self):
        pause = 5
        while True:
            started = time.time()
            try:
                self.run_once()
            except Exception as e:
                log.warning("remote sessions %s: %s", self.name, e)
            if self.connected:
                log.info("remote sessions: %s disconnected", self.name)
            self.connected = False
            mirror(self.name, {}, self.root)   # its sessions are unknown now: leave them off the board
            pause = 5 if time.time() - started > 60 else min(pause * 2, 300)
            time.sleep(pause)

    def start(self):
        threading.Thread(target=self.loop, name=f"remote-{self.name}", daemon=True).start()
