"""Linux media (MPRIS): parsing player properties, picking a player, the message,
and, where dbus-run-session exists, a fake player on a private session bus.

    uv run python tests/test_mpris.py
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from deskhub import mpris  # noqa: E402

problems = []


def check(cond, msg):
    if not cond:
        problems.append(msg)


# ---- pure parts ---------------------------------------------------------------
check(mpris.source_name("org.mpris.MediaPlayer2.spotify") == "Spotify", "spotify name")
check(mpris.source_name("org.mpris.MediaPlayer2.firefox.instance_1_42") == "Firefox", "firefox instance name")
check(mpris.source_name("org.mpris.MediaPlayer2.chromium.instance2345") == "Chromium", "chromium name")
check(mpris.source_name("org.mpris.MediaPlayer2.vlc") == "VLC", "vlc name")
check(mpris.source_name("org.mpris.MediaPlayer2.plasma-browser-integration") == "Browser", "plasma name")

props = {
    "PlaybackStatus": ("s", "Playing"),
    "Position": ("x", 61_500_000),
    "CanSeek": ("b", True),
    "Metadata": ("a{sv}", {
        "xesam:title": ("s", "Song"),
        "xesam:artist": ("as", ["A", "B"]),
        "xesam:album": ("s", "Album"),
        "mpris:length": ("x", 200_000_000),
        "mpris:trackid": ("o", "/com/spotify/track/1"),
        "mpris:artUrl": ("s", "https://open.spotify.com/image/abc"),
    }),
}
p = mpris.parse_player("org.mpris.MediaPlayer2.spotify", props)
check(p["title"] == "Song" and p["artist"] == "A, B" and p["album"] == "Album", f"metadata {p}")
check(p["dur"] == 200 and p["pos"] == 61.5 and p["can_seek"], f"times {p}")
check(p["art"] == "https://i.scdn.co/image/abc", f"spotify art url fixed: {p['art']}")
check(mpris.parse_player("x", {})["status"] == "Stopped", "empty player")

msg = mpris.build_message(p, 7)
check(msg == {"type": "media", "active": True, "playing": True, "title": "Song", "artist": "A, B",
              "album": "Album", "source": "Spotify", "pos": 61, "dur": 200, "can_seek": True, "art_id": 7},
      f"message {msg}")
check(mpris.build_message(None, 0) == {"type": "media", "active": False}, "no player")
no_track = {**p, "trackid": ""}
check(mpris.build_message(no_track, 0)["can_seek"] is False, "no trackid, no seek")

a = {**p, "bus": "a", "status": "Paused"}
b = {**p, "bus": "b", "status": "Playing"}
c = {**p, "bus": "c", "status": "Playing"}
check(mpris.pick_player([a, b, c], None)["bus"] == "b", "first playing")
check(mpris.pick_player([a, b, c], "c")["bus"] == "c", "last shown wins a tie")
check(mpris.pick_player([a], "a")["bus"] == "a", "paused last shown stays")
check(mpris.pick_player([a], None)["bus"] == "a", "paused one with a title")
check(mpris.pick_player([{**a, "title": ""}], None) is None, "nothing loaded")
check(mpris.pick_player([], "a") is None, "no players")

ff = "org.mpris.MediaPlayer2.firefox.instance_1_42"
check(mpris.is_ignored(ff, ["firefox"]), "firefox ignored")
check(mpris.is_ignored(ff, ["Firefox "]), "case and spaces don't matter")
check(not mpris.is_ignored("org.mpris.MediaPlayer2.spotify", ["firefox"]), "spotify not ignored")
check(not mpris.is_ignored(ff, []) and not mpris.is_ignored(ff, [""]), "empty list ignores nothing")
check(mpris.is_ignored("org.mpris.MediaPlayer2.plasma-browser-integration", ["plasma-browser-integration"]),
      "plasma browser integration ignored")

from deskhub.__main__ import media_ignore  # noqa: E402

check(media_ignore({}) == [] and media_ignore({"media": {}}) == [], "no ignore setting")
check(media_ignore({"media": {"ignore": "firefox"}}) == ["firefox"], "a single string works")
check(media_ignore({"media": {"ignore": ["firefox", "chromium"]}}) == ["firefox", "chromium"], "a list")

tmp = pathlib.Path(tempfile.mkdtemp())
from PIL import Image  # noqa: E402

cover = tmp / "cover art.png"
Image.new("RGB", (64, 40), (200, 10, 10)).save(cover)
check(mpris.read_art(cover.as_uri()) == cover.read_bytes(), "file:// cover")
check(mpris.read_art((tmp / "missing.png").as_uri()) is None, "missing cover")
check(mpris.read_art("") is None and mpris.read_art("data:xyz") is None, "no or odd cover")

# ---- a fake player on a private session bus -----------------------------------
FAKE_PLAYER = r'''
import sys
from jeepney import MessageType, message_bus, new_method_return
from jeepney.io.blocking import Proxy, open_dbus_connection

cover, log = sys.argv[1], sys.argv[2]
state = {"status": "Playing"}
conn = open_dbus_connection(bus="SESSION")
Proxy(message_bus, conn).RequestName("org.mpris.MediaPlayer2.spotify")
print("ready", flush=True)
while True:
    msg = conn.receive()
    if msg.header.message_type != MessageType.method_call:
        continue
    member = msg.header.fields.get(3)
    with open(log, "a") as f:
        f.write(f"{member} {msg.body}\n")
    if member == "GetAll":
        meta = {"xesam:title": ("s", "Fake Song"), "xesam:artist": ("as", ["Fake Artist"]),
                "mpris:length": ("x", 180_000_000), "mpris:trackid": ("o", "/fake/track/1"),
                "mpris:artUrl": ("s", cover)}
        body = {"PlaybackStatus": ("s", state["status"]), "Position": ("x", 30_000_000),
                "CanSeek": ("b", True), "Metadata": ("a{sv}", meta)}
        conn.send(new_method_return(msg, "a{sv}", (body,)))
    else:
        if member == "PlayPause":
            state["status"] = "Paused" if state["status"] == "Playing" else "Playing"
        conn.send(new_method_return(msg))
'''

CLIENT = r'''
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from deskhub.mpris import MprisMedia

async def main():
    m = MprisMedia()
    await m.start()
    msg, art = await m.snapshot()
    await m.command("toggle")
    await m.command("seek", 90)
    after, _ = await m.snapshot()
    hidden = MprisMedia(ignore=["Spotify"])
    await hidden.start()
    ignored, _ = await hidden.snapshot()
    print(json.dumps({"msg": msg, "art": len(art or b""), "after": after, "ignored": ignored}))

asyncio.run(main())
'''

if shutil.which("dbus-run-session") and sys.platform.startswith("linux"):
    import json

    (tmp / "player.py").write_text(FAKE_PLAYER)
    (tmp / "client.py").write_text(CLIENT)
    log = tmp / "calls.log"
    companion = str(pathlib.Path(__file__).resolve().parent.parent)
    script = (f'"{sys.executable}" "{tmp / "player.py"}" "{cover.as_uri()}" "{log}" > "{tmp / "ready"}" & '
              f'for i in $(seq 50); do grep -q ready "{tmp / "ready"}" && break; sleep 0.1; done; '
              f'"{sys.executable}" "{tmp / "client.py"}" "{companion}"; kill %1')
    r = subprocess.run(["dbus-run-session", "--", "sh", "-c", script], capture_output=True, text=True, timeout=60)
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        out = None
        problems.append(f"fake player run failed: {r.stdout[-500:]} {r.stderr[-1500:]}")
    if out:
        m = out["msg"]
        check(m.get("active") and m["title"] == "Fake Song" and m["artist"] == "Fake Artist", f"bus msg {m}")
        check(m["source"] == "Spotify" and m["dur"] == 180 and m["pos"] == 30 and m["can_seek"], f"bus times {m}")
        check(m["art_id"] > 0 and out["art"] > 0, f"bus cover {out['art']}")
        check(out["after"]["playing"] is False, f"toggle paused it {out['after']}")
        check(out["ignored"] == {"type": "media", "active": False}, f"ignored player hidden {out['ignored']}")
        calls = log.read_text() if log.exists() else ""
        check("PlayPause" in calls, f"PlayPause sent: {calls}")
        check("SetPosition ('/fake/track/1', 90000000)" in calls, f"SetPosition sent: {calls}")
else:
    print("(no dbus-run-session: skipped the fake player)")

shutil.rmtree(tmp, ignore_errors=True)
print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
