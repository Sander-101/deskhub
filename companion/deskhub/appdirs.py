"""Where things live, for both a source checkout (uv run) and a release build.

A release build is a PyInstaller folder with two programs: deskhub.exe (no
console: the tray companion) and deskhub-cli.exe (console: setup, flashing,
Claude Code hooks). Both take `-m module [args]` and `script.py [args]` like
python.exe does, so code that starts `sys.executable -m deskhub.x` keeps working.

Config: a source checkout uses companion/config.toml. An installed release uses
%APPDATA%/DeskHub/config.toml. A portable release (a file named `portable` next
to the exe) keeps config.toml next to the exe.
"""
import os
import pathlib
import shutil
import sys
import tomllib

FROZEN = bool(getattr(sys, "frozen", False))
SOURCE_ROOT = pathlib.Path(__file__).resolve().parents[1]   # companion/ in a checkout


def app_dir() -> pathlib.Path:
    """The folder holding the exes (release) or companion/ (checkout)."""
    return pathlib.Path(sys.executable).resolve().parent if FROZEN else SOURCE_ROOT


def bundle_dir() -> pathlib.Path:
    """Bundled read-only files: PyInstaller's data folder, or the companion/ folder."""
    return pathlib.Path(getattr(sys, "_MEIPASS", SOURCE_ROOT)) if FROZEN else SOURCE_ROOT


def repo_file(rel: str) -> pathlib.Path:
    """A file from the repo outside companion/ (e.g. firmware/main/fonts), bundled in releases."""
    return bundle_dir() / rel if FROZEN else SOURCE_ROOT.parent / rel


def as_firmware_dir(folder) -> pathlib.Path | None:
    """The firmware folder that `folder` names: itself, or its firmware/ when it is the
    repo. None when it is neither."""
    try:
        p = pathlib.Path(str(folder).strip().strip('"')).expanduser()
    except (OSError, RuntimeError, ValueError):
        return None
    for cand in (p, p / "firmware"):
        try:
            if (cand / "CMakeLists.txt").is_file() and (cand / "main").is_dir():
                return cand
        except OSError:
            pass
    return None


def firmware_dir(config=None) -> pathlib.Path:
    """The firmware source folder: `[firmware] path` in config.toml when it names one,
    else the one next to companion/. A release has none of its own, so there it is
    only found through the setting. The folder returned may not exist."""
    if config is not None:
        try:
            cfg = tomllib.loads(pathlib.Path(config).read_text(encoding="utf-8"))
            configured = (cfg.get("firmware") or {}).get("path")
        except (OSError, ValueError, AttributeError):
            configured = None
        found = as_firmware_dir(configured) if configured else None
        if found:
            return found
    return repo_file("firmware")


def portable() -> bool:
    return FROZEN and (app_dir() / "portable").exists()


def data_dir() -> pathlib.Path:
    """Where config.toml lives."""
    if not FROZEN or portable():
        return app_dir()
    return pathlib.Path(os.environ.get("APPDATA", pathlib.Path.home() / "AppData/Roaming")) / "DeskHub"


def default_config() -> pathlib.Path:
    """config.toml's usual place. A release creates it from the example on first use."""
    path = data_dir() / "config.toml"
    if FROZEN and not path.exists():
        example = bundle_dir() / "config.example.toml"
        if example.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(example, path)
    return path


def console_python() -> pathlib.Path:
    """A program that runs `-m module` with a console: python.exe, or deskhub-cli.exe."""
    if FROZEN:
        return app_dir() / "deskhub-cli.exe"
    py = pathlib.Path(sys.executable).with_name("python.exe")
    return py if py.is_file() else pathlib.Path(sys.executable)


def hidden_python() -> pathlib.Path:
    """A program that runs `-m module` without a console window: pythonw.exe, or deskhub.exe."""
    if FROZEN:
        return app_dir() / "deskhub.exe"
    if sys.platform != "win32":   # no console windows to hide: the venv's own python
        venv = SOURCE_ROOT / ".venv" / "bin" / "python"
        return venv if venv.is_file() else pathlib.Path(sys.executable)
    here = pathlib.Path(sys.executable).with_name("pythonw.exe")
    return here if here.is_file() else SOURCE_ROOT / ".venv" / "Scripts" / "pythonw.exe"
