"""Claude Code hook bridge for the desk hub. Standard library only.

Claude Code runs this as a hook command with the hook's JSON on stdin:

    python hook_bridge.py <Event>

It records whether the session is working or waiting for you in
~/.deskhub/claude_sessions/<session_id>.json, for the companion to show on the
board. Only the state, the project folder name, its git branch, the notification text
and, for the work map, which tools ran (name and kind) are stored, never prompts or tool input. It prints nothing and always exits 0, so it
can't get in Claude Code's way.
"""
import json
import os
import pathlib
import sys
import tempfile
import time

MAX_LEVELS = 12
WAITING = {
    "permission_prompt": "permission",
    "idle_prompt": "input",
    "elicitation_dialog": "input",
    "agent_needs_input": "input",
}
ASKS = {
    "AskUserQuestion": "Claude has a question for you",
    "ExitPlanMode": "Claude has a plan ready for your review",
}

MAP_EVENTS = 12   # recent tool calls kept for the work map
FILE_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "NotebookRead", "Glob", "Grep", "LS"}
SHELL_TOOLS = {"Bash", "BashOutput", "KillShell", "KillBash", "Monitor", "PowerShell"}
NET_TOOLS = {"WebFetch", "WebSearch"}
AGENT_TOOLS = {"Agent", "Task", "SendMessage", "TaskOutput", "TaskStop"}
TASK_TOOLS = {"TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "EnterPlanMode", "ExitPlanMode"}


def station(tool: str) -> str:
    """Which work-map station a tool belongs to."""
    low = tool.lower()
    if tool in FILE_TOOLS:
        return "files"
    if tool in SHELL_TOOLS:
        return "shell"
    if tool in NET_TOOLS:
        return "network"
    if tool in AGENT_TOOLS:
        return "agents"
    if tool == "Skill":
        return "skills"
    if tool in TASK_TOOLS:
        return "tasks"
    if any(w in low for w in ("browser", "playwright", "chrome", "puppeteer")):
        return "browser"
    return "tools"


def tool_label(tool: str) -> str:
    """"mcp__github__get_issue" -> "get_issue"; built-in tools keep their name."""
    if tool.startswith("mcp__"):
        return tool.rsplit("__", 1)[-1][:40]
    return tool[:40]


def git_branch(cwd: str) -> str:
    """The branch checked out in cwd, or "". Reads .git itself: this runs on every
    tool call, so it shouldn't start a git process each time."""
    if not cwd:
        return ""
    here = pathlib.Path(cwd)
    for folder in (here, *here.parents):
        dot = folder / ".git"
        try:
            if dot.is_file():   # a worktree: the file says where its git data is
                dot = folder / dot.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            elif not dot.is_dir():
                continue
            head = (dot / "HEAD").read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return ""
        prefix = "ref: refs/heads/"
        return head[len(prefix):][:80] if head.startswith(prefix) else ""
    return ""


def sessions_dir() -> pathlib.Path:
    return pathlib.Path.home() / ".deskhub" / "claude_sessions"


def ancestors(limit: int = MAX_LEVELS) -> list[int]:
    """Parent process ids, nearest first (Windows only; empty elsewhere)."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class ENTRY(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snap in (None, wintypes.HANDLE(-1).value):
        return []
    parent = {}
    try:
        e = ENTRY()
        e.dwSize = ctypes.sizeof(ENTRY)
        ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(e))
        while ok:
            parent[e.th32ProcessID] = e.th32ParentProcessID
            ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(e))
    finally:
        k32.CloseHandle(wintypes.HANDLE(snap))
    out, pid = [], os.getpid()
    while len(out) < limit:
        pid = parent.get(pid, 0)
        if not pid or pid in out:  # pids get reused, so guard against loops
            break
        out.append(pid)
    return out


def record(event: str, data: dict):
    sid = str(data.get("session_id") or "")
    if not sid or any(c in sid for c in "/\\:"):
        return
    path = sessions_dir() / f"{sid}.json"
    if event == "SessionEnd":
        path.unlink(missing_ok=True)
        return
    # The record so far: the work map's steps come from earlier runs of this hook.
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    state, message = "working", ""
    background = 0
    tool = str(data.get("tool_name") or "")
    if event == "Notification":
        state = WAITING.get(data.get("notification_type"), "")
        if not state:
            return
        if data.get("notification_type") == "idle_prompt" and old.get("background"):
            return   # quiet because it waits for its own background work, not for you
        message = " ".join(str(data.get("message") or "").split())[:200]
    elif event == "PermissionRequest":
        # A permission dialog is showing (terminal and desktop app alike).
        state, message = "permission", f"Claude wants to use {tool}" if tool else ""
    elif event == "PreToolUse":
        # Tools that stop and wait for you without a permission dialog.
        if tool not in ASKS:
            return
        state, message = "input", ASKS[tool]
    elif event == "Stop":
        # Finished its turn. The companion alerts once it has been idle a little
        # while (the desktop app never sends Claude Code's idle_prompt notification).
        # With background work still running it isn't finished: Claude Code wakes the
        # session when that work ends.
        tasks = data.get("background_tasks")
        background = len(tasks) if isinstance(tasks, list) else 0
        state = "working" if background else "idle"
    elif event not in ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure"):
        return
    cwd = str(data.get("cwd") or "")
    # The work map: which station each step touched.
    events = old.get("events") if isinstance(old.get("events"), list) else []
    counts = old.get("counts") if isinstance(old.get("counts"), dict) else {}
    step = None
    if event == "UserPromptSubmit":
        step = ("you", "Prompt")
    elif event in ("PostToolUse", "PostToolUseFailure") and tool:
        step = (station(tool), tool_label(tool))
    elif event == "Stop":
        step = ("model", "Reply")
    if step:
        ev = {"st": step[0], "name": step[1], "t": round(time.time(), 1)}
        if event == "PostToolUseFailure":
            ev["fail"] = True   # the map shows it red
        events = (events + [ev])[-MAP_EVENTS:]
        counts[step[0]] = int(counts.get(step[0], 0)) + 1
    rec = {
        "state": state,
        "cwd": cwd,
        # Either slash, so a Windows path names its folder on any OS.
        "project": os.path.basename(cwd.replace("\\", "/").rstrip("/")),
        "branch": git_branch(cwd),
        "message": message,
        "background": background,   # tasks still running after the turn ended
        "updated": int(time.time()),
        "pids": ancestors(),
        "events": events,
        "counts": counts,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(rec, f)
    os.replace(tmp, path)


def main():
    try:
        event = sys.argv[1] if len(sys.argv) > 1 else ""
        record(event, json.loads(sys.stdin.buffer.read()))
    except Exception:
        pass  # never break Claude Code over this


if __name__ == "__main__":
    main()
