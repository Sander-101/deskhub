"""Start the companion when you sign in to Windows, hidden (no console window).

    uv run deskhub-install            # add the login shortcut
    uv run deskhub-install --remove   # take it away again

It puts a shortcut in your Startup folder that runs the companion with pythonw,
so no terminal window opens. Its log goes to ~/.deskhub/companion.log.

On Linux it is a systemd user service instead (~/.config/systemd/user/), started
with the graphical session; its log is `journalctl --user -u deskhub-companion`.
"""
import argparse
import os
import pathlib
import subprocess
import sys

from .appdirs import FROZEN, app_dir, default_config, hidden_python

COMPANION_DIR = app_dir()
LINUX = sys.platform.startswith("linux")
LINK_NAME = "deskhub-companion.service" if LINUX else "Desk Hub companion.lnk"


def startup_dir() -> pathlib.Path:
    if LINUX:
        return pathlib.Path(os.environ.get("XDG_CONFIG_HOME", pathlib.Path.home() / ".config")) / "systemd/user"
    return pathlib.Path(os.environ.get("APPDATA", pathlib.Path.home() / "AppData/Roaming")) \
        / "Microsoft/Windows/Start Menu/Programs/Startup"


def link_path() -> pathlib.Path:
    return startup_dir() / LINK_NAME


def pythonw() -> pathlib.Path:
    """pythonw.exe next to the Python running this (the project's .venv under uv), or deskhub.exe."""
    return hidden_python()


def command(frozen: bool = FROZEN) -> str:
    """How to run this tool again: the release has no uv, only deskhub-cli.exe."""
    return "deskhub-cli startup" if frozen else "uv run deskhub-startup"


def installed() -> bool:
    return link_path().is_file()


def unit_text(python: pathlib.Path, config: pathlib.Path, workdir: pathlib.Path) -> str:
    """The systemd user service that runs the companion for the graphical session."""
    return ("[Unit]\n"
            "Description=Desk Hub companion\n"
            "After=graphical-session.target\n"
            "PartOf=graphical-session.target\n\n"
            "[Service]\n"
            f"WorkingDirectory={workdir}\n"
            f'ExecStart="{python}" -m deskhub --config "{config}"\n'
            "Restart=on-failure\n"
            "RestartSec=10\n\n"
            "[Install]\n"
            "WantedBy=graphical-session.target\n")


def _systemctl(*args: str) -> bool:
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def install(config: pathlib.Path | None = None) -> pathlib.Path:
    """Create (or refresh) the Startup shortcut. Returns its path."""
    config = (config or default_config()).resolve()
    if LINUX:
        unit = link_path()
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(unit_text(pythonw(), config, COMPANION_DIR), encoding="utf-8")
        _systemctl("daemon-reload")
        _systemctl("enable", LINK_NAME)
        return unit
    link = link_path()
    link.parent.mkdir(parents=True, exist_ok=True)
    # Paths travel in environment variables, so no quoting games in the script.
    env = {**os.environ, "DH_LINK": str(link), "DH_EXE": str(pythonw()),
           "DH_ARGS": ("" if FROZEN else "-m deskhub ") + f'--tray --config "{config}"', "DH_DIR": str(COMPANION_DIR)}
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:DH_LINK); "
              "$s.TargetPath = $env:DH_EXE; $s.Arguments = $env:DH_ARGS; "
              "$s.WorkingDirectory = $env:DH_DIR; $s.Description = 'Desk Hub companion'; "
              "$s.WindowStyle = 7; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                   env=env, check=True, capture_output=True)
    return link


def remove() -> bool:
    """Delete the shortcut. Returns whether there was one."""
    link = link_path()
    if link.is_file():
        if LINUX:
            _systemctl("disable", "--now", LINK_NAME)
        link.unlink()
        if LINUX:
            _systemctl("daemon-reload")
        return True
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--remove", action="store_true", help="stop starting with Windows")
    ap.add_argument("--config", help="config.toml to use (default: the companion's)")
    args = ap.parse_args()
    if args.remove:
        print("Removed: the companion no longer starts with Windows." if remove()
              else "The companion wasn't set to start with Windows.")
        return
    if not pythonw().is_file():
        sys.exit(f"{pythonw()} is missing. Install Desk Hub again." if FROZEN else
                 f"{pythonw().name} not found at {pythonw()}. Run `uv sync` in {COMPANION_DIR} first.")
    link = install(pathlib.Path(args.config) if args.config else None)
    if LINUX:
        print(f"Done: the companion starts with your desktop session ({link}).\n"
              f"Start it now: systemctl --user start {LINK_NAME}\n"
              f"Its log: journalctl --user -u {LINK_NAME} -f. To undo: {command()} --remove")
        return
    print(f"Done: the companion starts hidden when you sign in ({link}).\n"
          f"Its log is ~/.deskhub/companion.log. To undo: {command()} --remove")


if __name__ == "__main__":
    main()
