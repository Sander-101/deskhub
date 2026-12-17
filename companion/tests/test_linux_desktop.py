"""Linux shortcut tiles and mute states, against fake ydotool / wpctl / xdg-open /
loginctl programs on PATH that record how they were called.

    uv run python tests/test_linux_desktop.py
"""
import os
import pathlib
import stat
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from deskhub import linux_desktop as ld  # noqa: E402

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


# ---- key combinations ---------------------------------------------------------
check(ld.parse_combo("ctrl+shift+m") == [(29, "ctrl"), (42, "shift"), (50, "m")], "ctrl+shift+m")
check(ld.parse_combo("Win + L") == [(125, "super"), (38, "l")], "win+l, spaces and case")
check(ld.parse_combo("alt+f4")[1] == (62, "F4") and ld.parse_combo("f12") == [(88, "F12")], "function keys")
check(ld.parse_combo("ctrl+/")[1] == (53, "slash") and ld.parse_combo("1") == [(2, "1")], "symbols and digits")
check(ld.parse_combo("media_play_pause") == [(164, "XF86AudioPlay")], "media key")
try:
    ld.parse_combo("ctrl+banana")
    problems.append("unknown key accepted")
except ValueError as e:
    check("unknown key 'banana'" in str(e), f"unknown key message: {e}")
check(ld.ydotool_args([(29, "ctrl"), (50, "m")]) == ["29:1", "50:1", "50:0", "29:0"], "ydotool presses")

# ---- fake programs --------------------------------------------------------------
if sys.platform.startswith("linux"):
    tmp = pathlib.Path(tempfile.mkdtemp())
    calls = tmp / "calls"
    muted = tmp / "muted"

    def fake(name: str, body: str = ""):
        p = tmp / name
        p.write_text(f'#!/bin/sh\necho "{name} $*" >> "{calls}"\n{body}\n')
        p.chmod(p.stat().st_mode | stat.S_IEXEC)

    fake("ydotool")
    fake("xdg-open")
    fake("loginctl")
    fake("wpctl", f'if [ "$1" = get-volume ]; then if [ -f "{muted}" ]; then echo "Volume: 0.40 [MUTED]"; '
                  f'else echo "Volume: 0.40"; fi; fi')
    os.environ["PATH"] = f"{tmp}{os.pathsep}/usr/bin{os.pathsep}/bin"

    def recorded() -> list[str]:
        lines = calls.read_text().splitlines() if calls.exists() else []
        calls.unlink(missing_ok=True)
        return lines

    ld.press_combo("ctrl+shift+m")
    check(recorded() == ["ydotool key 29:1 42:1 50:1 50:0 42:0 29:0"], "combo through ydotool")

    check(ld.is_muted(ld.SOURCE) is False, "mic not muted")
    muted.touch()
    check(ld.is_muted(ld.SINK) is True, "speaker muted")
    check(recorded() == ["wpctl get-volume @DEFAULT_AUDIO_SOURCE@", "wpctl get-volume @DEFAULT_AUDIO_SINK@"],
          "default devices asked")
    check(ld.set_muted(ld.SOURCE, True) and recorded() == ["wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 1"], "mute mic")

    ld.volume("up")
    ld.volume("mute")
    check(recorded() == ["wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ 5%+", "wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"],
          "volume tiles")
    ld.lock()
    check(recorded() == ["loginctl lock-session"], "lock")

    from deskhub import audio_state, shortcuts  # noqa: E402

    check(audio_state.read_states() == {"speaker_mute": True, "mic_mute": True}, "read_states through wpctl")
    recorded()
    check(audio_state.toggle_mic() is False and recorded()[-1] == "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0",
          "toggle_mic unmutes")
    check(shortcuts.combo_problem("ctrl+shift+m") is None, "combo_problem ok")
    check("banana" in (shortcuts.combo_problem("ctrl+banana") or ""), "combo_problem bad key")
    tile = {"label": "Docs", "action": "open", "target": "~/Documents", "icon": "", "state": ""}
    shortcuts.run_tile(tile)
    import time

    for _ in range(50):   # xdg-open is started in the background
        if calls.exists():
            break
        time.sleep(0.05)
    check(recorded() == [f"xdg-open {pathlib.Path.home() / 'Documents'}"], "open tile through xdg-open")

    import shutil

    shutil.rmtree(tmp, ignore_errors=True)

print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
