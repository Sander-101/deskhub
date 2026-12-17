"""Apps page: config entries, the board message and the APP1 logo frame.

    uv run python tests/test_apps.py
"""
import io
import struct
import sys

from PIL import Image

from deskhub.apps import apps_message, load_apps, logo_bytes, logo_frame

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


apps = load_apps({"apps": [
    {"label": "GitHub", "target": "https://github.com", "color": "#24292f"},
    {"label": "Spotify", "target": "spotify"},
    {"label": "ORBIIT", "target": "https://orbiit.home"},
    {"label": "Empty", "target": ""},
]})
check(len(apps) == 3, f"empty target dropped: {apps}")
check(apps[0]["action"] == "open" and apps[1]["action"] == "run", "URL opens, program runs")
check(apps_message(apps)["tiles"][0] == {"label": "GitHub", "icon": "public", "color": "#24292f"}, "message")
check(logo_bytes(apps[2]) is None, "a .home page gets no guessed logo")

im = Image.new("RGBA", (200, 100), (255, 0, 0, 255))
buf = io.BytesIO()
im.save(buf, "PNG")
frame = logo_frame(3, buf.getvalue(), 96)
idx, w, h = struct.unpack("<IHH", frame[4:12])
check(frame[:4] == b"APP1" and (idx, w, h) == (3, 96, 96), "header")
check(len(frame) == 12 + 96 * 96 * 3, f"size {len(frame)}")
alpha = frame[12 + 96 * 96 * 2:]
check(alpha[0] == 0 and alpha[48 * 96 + 48] == 255, "transparent margin, opaque logo")

print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
sys.exit(1 if problems else 0)
