"""Shortcut tiles that light up: which Windows state each tile shows, and the
message the board gets. Reads (never changes) the real mute states on Windows.

    uv run python tests/test_tiles.py
"""
import os
import pathlib
import sys
import time

from deskhub import audio_state
from deskhub.shortcuts import lit_message, load_tiles, tile_state

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


check(tile_state({"action": "volume", "target": "mute"}) == "speaker_mute", "system mute tile -> speaker")
check(tile_state({"action": "volume", "target": "up"}) == "", "volume up has no state")
check(tile_state({"action": "mic"}) == "mic_mute", "mic action -> mic")
check(tile_state({"action": "keys", "target": "ctrl+shift+m", "icon": "mic_off"}) == "mic_mute", "mic icon -> mic")
check(tile_state({"action": "keys", "icon": "mic_off", "state": ""}) == "", "state = '' turns it off")
check(tile_state({"action": "run", "state": "speaker_mute"}) == "speaker_mute", "explicit state")
check(tile_state({"action": "run", "state": "bogus"}) == "", "unknown state ignored")

tiles = load_tiles({"tiles": [
    {"label": "Mic", "action": "mic", "icon": "mic_off"},
    {"label": "Mute", "action": "volume", "target": "mute"},
    {"label": "Vol +", "action": "volume", "target": "up"},
]})
check([t["state"] for t in tiles] == ["mic_mute", "speaker_mute", ""], f"states loaded: {tiles}")
check(lit_message(tiles, {"mic_mute": True, "speaker_mute": False}) == {"type": "tile_state", "on": [0]}, "mic lit")
check(lit_message(tiles, {"mic_mute": True, "speaker_mute": True})["on"] == [0, 1], "both lit")
check(lit_message(tiles, {})["on"] == [], "no devices -> nothing lit")

if sys.platform == "win32":
    audio_state.com_thread()
    st = audio_state.read_states()
    if st or not os.environ.get("CI"):
        check(isinstance(st.get("speaker_mute"), bool), f"speaker mute readable: {st}")
    else:
        print("skip speaker mute: no audio device (CI runner)")

# Linux: a "run" tile whose program isn't installed says so instead of failing silently.
if sys.platform.startswith("linux"):
    import tempfile

    from deskhub.shortcuts import run_tile

    try:
        run_tile({"label": "Terminal", "action": "run", "target": "wt.exe"})
        problems.append("missing program raised nothing")
    except RuntimeError as e:
        check("wt.exe" in str(e) and "not found" in str(e), f"missing program message: {e}")
    marker = pathlib.Path(tempfile.mkdtemp()) / "ran"
    run_tile({"label": "Touch", "action": "run", "target": f'touch "{marker}"'})
    for _ in range(50):
        if marker.exists():
            break
        time.sleep(0.05)
    check(marker.exists(), "a run tile with arguments runs through the shell")

print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
sys.exit(1 if problems else 0)
