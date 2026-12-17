"""What shortcut tiles and the mute states do on a Linux desktop.

- Key combinations: `ydotool` (works on Wayland and X11, needs its ydotoold service)
  or, on X11, `xdotool`. Key names are the same as on Windows ("ctrl+shift+m", "win+l").
- Opening files, folders and links: `xdg-open`.
- Volume and mute: `wpctl` (PipeWire), falling back to `pactl` (PulseAudio).
- Locking: `loginctl lock-session`.
"""
import logging
import os
import shutil
import subprocess

log = logging.getLogger(__name__)

# name -> (Linux input event code for ydotool, X keysym for xdotool).
# Names follow pynput's Key names, which the Windows side uses.
KEYS: dict[str, tuple[int, str]] = {
    "esc": (1, "Escape"), "minus": (12, "minus"), "equal": (13, "equal"), "backspace": (14, "BackSpace"),
    "tab": (15, "Tab"), "enter": (28, "Return"), "space": (57, "space"), "caps_lock": (58, "Caps_Lock"),
    "ctrl": (29, "ctrl"), "ctrl_l": (29, "Control_L"), "ctrl_r": (97, "Control_R"),
    "shift": (42, "shift"), "shift_l": (42, "Shift_L"), "shift_r": (54, "Shift_R"),
    "alt": (56, "alt"), "alt_l": (56, "Alt_L"), "alt_r": (100, "Alt_R"), "alt_gr": (100, "ISO_Level3_Shift"),
    "cmd": (125, "super"), "cmd_l": (125, "Super_L"), "cmd_r": (126, "Super_R"),
    "home": (102, "Home"), "end": (107, "End"), "page_up": (104, "Prior"), "page_down": (109, "Next"),
    "up": (103, "Up"), "down": (108, "Down"), "left": (105, "Left"), "right": (106, "Right"),
    "insert": (110, "Insert"), "delete": (111, "Delete"), "menu": (127, "Menu"),
    "print_screen": (99, "Print"), "pause": (119, "Pause"), "num_lock": (69, "Num_Lock"),
    "scroll_lock": (70, "Scroll_Lock"),
    "media_volume_mute": (113, "XF86AudioMute"), "media_volume_down": (114, "XF86AudioLowerVolume"),
    "media_volume_up": (115, "XF86AudioRaiseVolume"), "media_play_pause": (164, "XF86AudioPlay"),
    "media_next": (163, "XF86AudioNext"), "media_previous": (165, "XF86AudioPrev"),
}
for _i, _code in enumerate((59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 87, 88), start=1):
    KEYS[f"f{_i}"] = (_code, f"F{_i}")
for _ch, _code in zip("1234567890", range(2, 12)):
    KEYS[_ch] = (_code, _ch)
for _row, _start in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)):
    for _j, _ch in enumerate(_row):
        KEYS[_ch] = (_start + _j, _ch)
for _ch, _code, _sym in (("-", 12, "minus"), ("=", 13, "equal"), ("[", 26, "bracketleft"),
                         ("]", 27, "bracketright"), (";", 39, "semicolon"), ("'", 40, "apostrophe"),
                         ("`", 41, "grave"), ("\\", 43, "backslash"), (",", 51, "comma"), (".", 52, "period"),
                         ("/", 53, "slash")):
    KEYS[_ch] = (_code, _sym)

_ALIASES = {"win": "cmd", "windows": "cmd", "super": "cmd", "meta": "cmd", "control": "ctrl", "escape": "esc",
            "return": "enter", "del": "delete", "pgup": "page_up", "pgdn": "page_down"}


def parse_combo(combo: str) -> list[tuple[int, str]]:
    """The keys in "ctrl+shift+m"; ValueError names one it doesn't know."""
    keys = []
    for part in combo.lower().replace(" ", "").split("+"):
        name = _ALIASES.get(part, part)
        if name not in KEYS:
            raise ValueError(f"unknown key {part!r} in {combo!r}")
        keys.append(KEYS[name])
    return keys


def ydotool_args(keys: list[tuple[int, str]]) -> list[str]:
    """`ydotool key` presses: code:1 for down, code:0 for up, released in reverse."""
    return [f"{code}:1" for code, _ in keys] + [f"{code}:0" for code, _ in reversed(keys)]


def _x11() -> bool:
    return os.environ.get("XDG_SESSION_TYPE") == "x11" or (
        bool(os.environ.get("DISPLAY")) and not os.environ.get("WAYLAND_DISPLAY"))


def press_combo(combo: str):
    keys = parse_combo(combo)
    if shutil.which("ydotool"):
        r = subprocess.run(["ydotool", "key", *ydotool_args(keys)], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return
        log.warning("ydotool failed (is the ydotoold service running?): %s", (r.stderr or r.stdout).strip())
    if _x11() and shutil.which("xdotool"):
        subprocess.run(["xdotool", "key", "--clearmodifiers", "+".join(sym for _, sym in keys)],
                       check=True, timeout=5)
        return
    raise RuntimeError("can't press keys: install ydotool and start its service "
                       "(systemctl --user enable --now ydotool), or xdotool on X11")


def open_path(target: str):
    """A file, folder or link, in its usual program."""
    subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def lock():
    subprocess.run(["loginctl", "lock-session"], check=False, timeout=5)


# ---- volume and mute ----------------------------------------------------------

SINK, SOURCE = "sink", "source"   # speakers, microphone
_WPCTL = {SINK: "@DEFAULT_AUDIO_SINK@", SOURCE: "@DEFAULT_AUDIO_SOURCE@"}
_PACTL = {SINK: ("sink", "@DEFAULT_SINK@"), SOURCE: ("source", "@DEFAULT_SOURCE@")}


def _run(args: list[str]) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None


def is_muted(device: str) -> bool | None:
    """Whether the default speaker or microphone is muted; None when there's none or no tool."""
    if shutil.which("wpctl"):
        r = _run(["wpctl", "get-volume", _WPCTL[device]])
        if r and r.returncode == 0 and r.stdout.startswith("Volume:"):
            return "[MUTED]" in r.stdout
    if shutil.which("pactl"):
        kind, name = _PACTL[device]
        r = _run(["pactl", f"get-{kind}-mute", name])
        if r and r.returncode == 0 and ":" in r.stdout:
            return r.stdout.split(":", 1)[1].strip().lower() in ("yes", "true", "1")
    return None


def set_muted(device: str, muted: bool) -> bool:
    if shutil.which("wpctl"):
        r = _run(["wpctl", "set-mute", _WPCTL[device], "1" if muted else "0"])
        if r and r.returncode == 0:
            return True
    if shutil.which("pactl"):
        kind, name = _PACTL[device]
        r = _run(["pactl", f"set-{kind}-mute", name, "1" if muted else "0"])
        return bool(r and r.returncode == 0)
    return False


def volume(step: str):
    """"up", "down" (5 % at a time) or "mute" (toggles) on the default speaker."""
    if shutil.which("wpctl"):
        sink = _WPCTL[SINK]
        args = {"up": ["set-volume", "-l", "1.0", sink, "5%+"], "down": ["set-volume", sink, "5%-"],
                "mute": ["set-mute", sink, "toggle"]}[step]
        _run(["wpctl", *args])
    elif shutil.which("pactl"):
        args = {"up": ["set-sink-volume", "@DEFAULT_SINK@", "+5%"], "down": ["set-sink-volume", "@DEFAULT_SINK@", "-5%"],
                "mute": ["set-sink-mute", "@DEFAULT_SINK@", "toggle"]}[step]
        _run(["pactl", *args])
    else:
        log.warning("volume tiles need wpctl (PipeWire) or pactl (PulseAudio)")
