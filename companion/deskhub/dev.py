"""GitHub page, Status view: open pull requests, CI runs and today's commits.

Repositories come from config.toml:

    [dev]
    repos = ["Sander-101/labor", "Sander-101/deskhub@linux-companion"]

`@branch` counts commits on that branch instead of the default one. The token is
the GitHub one DeskHub already has (`deskhub-setup github`), or else the one the
`gh` command line is logged in with. It needs read access to the repositories.
"""
import datetime as dt
import logging
import shutil
import subprocess

import httpx

from .lab import latin

log = logging.getLogger(__name__)

API = "https://api.github.com"
ROWS = 4


def token() -> str:
    from .github import get_token

    t = get_token()
    if t or not shutil.which("gh"):
        return t
    try:
        # `gh auth token` prints the token gh is logged in with (from the system keyring).
        return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as e:
        log.debug("gh auth token: %s", e)
        return ""


def ago(when: str, now: dt.datetime) -> str:
    try:
        t = dt.datetime.fromisoformat(when.replace("Z", "+00:00"))
    except ValueError:
        return ""
    s = max(0, int((now - t).total_seconds()))
    if s < 3600:
        return f"{max(1, s // 60)}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


PR_QUERY = """query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) {
  pullRequests(states: OPEN, first: 10, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes {
    number title isDraft updatedAt mergeable
    commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } } } } }"""


class Dev:
    def __init__(self, cfg: dict, get_token=token, clock=None):
        dcfg = cfg.get("dev") or {}
        self.repos = [str(r) for r in dcfg.get("repos") or []]
        self.enabled = bool(self.repos)
        self._get_token = get_token
        self._now = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.msg: dict | None = None

    def _client(self, tok: str) -> httpx.Client:
        return httpx.Client(base_url=API, timeout=15, headers={
            "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "User-Agent": "deskhub"})

    def collect(self, c: httpx.Client) -> dict:
        now = self._now()
        midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        prs, runs, commits = [], [], {}
        for spec in self.repos:
            full, _, branch = spec.partition("@")
            owner, name = full.split("/", 1)
            r = c.post("/graphql", json={"query": PR_QUERY, "variables": {"owner": owner, "name": name}})
            r.raise_for_status()
            nodes = (((r.json().get("data") or {}).get("repository") or {}).get("pullRequests") or {}).get("nodes") or []
            for p in nodes:
                rollup = (((p.get("commits") or {}).get("nodes") or [{}])[0].get("commit") or {}).get("statusCheckRollup") or {}
                checks = rollup.get("state")
                if p.get("isDraft"):
                    state, note = "", "draft"
                elif checks in ("FAILURE", "ERROR"):
                    state, note = "bad", "checks failed"
                elif checks in ("PENDING", "EXPECTED"):
                    state, note = "run", "checks running"
                elif p.get("mergeable") == "CONFLICTING":
                    state, note = "bad", "merge conflict"
                else:
                    state, note = "warn", "ready to merge"   # waiting for you
                prs.append({"t": latin(f"#{p['number']} {p['title']}", 63), "m": latin(f"{name} · {note}", 47),
                            "age": ago(p.get("updatedAt", ""), now), "state": state, "_at": p.get("updatedAt", "")})

            r = c.get(f"/repos/{full}/actions/runs", params={"per_page": 5})
            r.raise_for_status()
            for run in r.json().get("workflow_runs") or []:
                done = run.get("status") == "completed"
                concl = run.get("conclusion")
                state = "run" if not done else "ok" if concl == "success" else "" if concl in ("skipped", "cancelled") else "bad"
                runs.append({"t": latin(run.get("display_title") or run.get("name") or "?", 63),
                             "m": latin(f"{name} · {run.get('name', '')} · {run.get('head_branch', '')}", 47),
                             "age": ago(run.get("created_at", ""), now), "state": state, "_at": run.get("created_at", "")})

            params = {"since": midnight.isoformat(), "per_page": 100}
            if branch:
                params["sha"] = branch
            r = c.get(f"/repos/{full}/commits", params=params)
            r.raise_for_status()
            commits[name] = len(r.json())

        def when(x):
            try:
                return dt.datetime.fromisoformat(x.pop("_at").replace("Z", "+00:00"))
            except ValueError:
                return dt.datetime.min.replace(tzinfo=dt.timezone.utc)
        prs = [p for _, p in sorted(((when(p), p) for p in prs), key=lambda t: t[0], reverse=True)]
        timed = sorted(((when(x), x) for x in runs), key=lambda t: t[0], reverse=True)
        runs = [x for _, x in timed]
        today = [x for t, x in timed if t >= midnight]
        failed = sum(1 for x in today if x["state"] == "bad")
        passed = sum(1 for x in today if x["state"] == "ok")
        waiting = sum(1 for p in prs if p["state"] in ("warn", "bad"))
        by_repo = {}
        for p in prs:
            repo = p["m"].split(" · ")[0]
            by_repo[repo] = by_repo.get(repo, 0) + 1
        stats = [
            {"l": "OPEN PRS", "v": str(len(prs)), "sub": ", ".join(f"{k} {v}" for k, v in by_repo.items()) or "all merged",
             "state": "warn" if waiting else "ok"},
            {"l": "CI TODAY", "v": f"{passed}/{len(today)}" if today else "-",
             "sub": f"{failed} failed" if failed else "all green" if today else "no runs today",
             "state": "bad" if failed else "ok"},
            {"l": "COMMITS TODAY", "v": str(sum(commits.values())),
             "sub": ", ".join(f"{k} {v}" for k, v in commits.items() if v) or "none yet", "state": "ok"},
        ]
        return {"type": "dev", "stats": stats, "prs": prs[:ROWS], "ci": runs[:ROWS]}

    def poll(self) -> dict | None:
        tok = self._get_token()
        if not tok:
            log.info("dev: no GitHub token (run `gh auth login` or `uv run deskhub-setup github`)")
            return None
        with self._client(tok) as c:
            msg = self.collect(c)
        if msg == self.msg:
            return None
        self.msg = msg
        return msg
