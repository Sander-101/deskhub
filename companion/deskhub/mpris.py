"""Now playing on Linux, from MPRIS (Spotify, browsers/YouTube, VLC, mpv...).

MPRIS is the D-Bus interface media players on Linux publish themselves under
(org.mpris.MediaPlayer2.<name>); it is what `playerctl` and the desktop's own media
controls use. This is the Linux side of media.py: the same messages and cover
frames, from the same calls (start, snapshot, current_art, command).

D-Bus calls go through jeepney (pure Python, installed with keyring on Linux) on one
worker thread, so they never block the companion's event loop.
"""
import asyncio
import logging
import pathlib
import urllib.parse
from urllib.request import url2pathname
import zlib
from concurrent.futures import ThreadPoolExecutor

from .text import ascii_fold

log = logging.getLogger(__name__)

PREFIX = "org.mpris.MediaPlayer2."
OBJECT_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
CALL_TIMEOUT_S = 2
ART_MAX_BYTES = 8 * 2**20

# Bus names that _source_name doesn't already know.
_LINUX_SOURCES = {
    "chromium": "Chromium",
    "plasma-browser-integration": "Browser",
    "mpv": "mpv",
    "elisa": "Elisa",
    "strawberry": "Strawberry",
    "rhythmbox": "Rhythmbox",
}


def source_name(bus_name: str) -> str:
    """"org.mpris.MediaPlayer2.firefox.instance_1_42" -> "Firefox"."""
    from .media import _source_name   # media.py imports this module at its end

    short = bus_name.removeprefix(PREFIX).split(".instance")[0]
    return _LINUX_SOURCES.get(short.lower()) or _source_name(short)


def _plain(value):
    """jeepney gives variants as (signature, value); unwrap them, nested ones too."""
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        value = value[1]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _text(value) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value if v)
    return str(value or "")


def art_url(url: str) -> str:
    """Spotify once published covers under open.spotify.com/image, which doesn't serve them."""
    return url.replace("https://open.spotify.com/image/", "https://i.scdn.co/image/")


def parse_player(bus_name: str, props: dict) -> dict:
    """What we need from a player's org.mpris.MediaPlayer2.Player properties."""
    p = _plain(props)
    meta = p.get("Metadata") or {}
    length_us = meta.get("mpris:length") or 0
    return {
        "bus": bus_name,
        "status": str(p.get("PlaybackStatus", "Stopped")),
        "title": _text(meta.get("xesam:title")),
        "artist": _text(meta.get("xesam:artist") or meta.get("xesam:albumArtist")),
        "album": _text(meta.get("xesam:album")),
        "art": art_url(_text(meta.get("mpris:artUrl"))),
        "trackid": str(meta.get("mpris:trackid") or ""),
        "dur": max(int(length_us), 0) / 1e6,
        "pos": max(int(p.get("Position") or 0), 0) / 1e6,
        "can_seek": bool(p.get("CanSeek", False)),
    }


def is_ignored(bus_name: str, ignore) -> bool:
    """True when the player matches an entry of [media] ignore, e.g. "firefox" for
    org.mpris.MediaPlayer2.firefox.instance_1_42. Case doesn't matter."""
    short = bus_name.removeprefix(PREFIX).split(".instance")[0].lower()
    return any(str(i).strip().lower() in short for i in ignore if str(i).strip())


def pick_player(players: list[dict], last_bus: str | None) -> dict | None:
    """The one to show: one that's playing (the last shown wins a tie), else the last
    shown, else one that's paused with something loaded."""
    playing = [p for p in players if p["status"] == "Playing"]
    if playing:
        return next((p for p in playing if p["bus"] == last_bus), playing[0])
    last = next((p for p in players if p["bus"] == last_bus and p["title"]), None)
    if last:
        return last
    return next((p for p in players if p["status"] == "Paused" and p["title"]), None)


def build_message(player: dict | None, art_id: int) -> dict:
    if player is None or not player["title"]:
        return {"type": "media", "active": False}
    dur = player["dur"]
    pos = min(player["pos"], dur) if dur > 0 else player["pos"]
    return {
        "type": "media",
        "active": True,
        "playing": player["status"] == "Playing",
        "title": ascii_fold(player["title"], 120),
        "artist": ascii_fold(player["artist"], 90),
        "album": ascii_fold(player["album"], 90),
        "source": source_name(player["bus"]),
        "pos": int(pos),
        "dur": int(dur),
        "can_seek": bool(player["can_seek"] and dur > 0 and player["trackid"]),
        "art_id": art_id,
    }


def read_art(url: str) -> bytes | None:
    """A cover from file:// (browsers write them to /tmp) or http(s) (Spotify)."""
    if not url:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "file":
        path = pathlib.Path(url2pathname(parts.path))   # also C:/ on Windows
        if path.is_file() and path.stat().st_size <= ART_MAX_BYTES:
            return path.read_bytes()
        return None
    if parts.scheme in ("http", "https"):
        import httpx

        r = httpx.get(url, timeout=5, follow_redirects=True)
        r.raise_for_status()
        return r.content[:ART_MAX_BYTES]
    return None


class MprisMedia:
    def __init__(self, ignore=()):
        self.ignore = list(ignore)   # [media] ignore: players never shown
        self._conn = None
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="mpris")
        self._last_bus: str | None = None
        self._player: dict | None = None
        self._thumb_key = None
        self._art_id = 0
        self._art_frame = None
        self._warned = False

    async def start(self):
        try:
            await self._run(self._connect)
        except Exception as e:
            log.warning("media sessions unavailable (no D-Bus session bus?): %s", e)

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    # ---- on the worker thread ------------------------------------------------

    def _connect(self):
        from jeepney.io.blocking import open_dbus_connection

        self._conn = open_dbus_connection(bus="SESSION")

    def _call(self, msg):
        from jeepney import MessageType

        reply = self._conn.send_and_get_reply(msg, timeout=CALL_TIMEOUT_S)
        if reply.header.message_type == MessageType.error:
            raise RuntimeError(f"{reply.header.fields} {reply.body}")
        return reply.body

    def _players(self) -> list[dict]:
        from jeepney import DBusAddress, message_bus, new_method_call
        from jeepney.wrappers import Properties

        if self._conn is None:
            self._connect()
        names = self._call(new_method_call(message_bus, "ListNames"))[0]
        players = []
        for name in sorted(n for n in names if n.startswith(PREFIX)):
            addr = DBusAddress(OBJECT_PATH, bus_name=name, interface=PLAYER_IFACE)
            try:
                props = self._call(Properties(addr).get_all())[0]
            except Exception as e:  # a player that went away or hangs
                log.debug("MPRIS %s didn't answer: %s", name, e)
                continue
            players.append(parse_player(name, props))
        return players

    def _shown_players(self) -> list[dict]:
        players = self._players()
        if self.ignore:
            players = [p for p in players if not is_ignored(p["bus"], self.ignore)]
        return players

    def _snapshot(self) -> tuple[dict, bytes | None]:
        from .media import to_rgb565_frame

        try:
            players = self._shown_players()
        except Exception as e:
            if not self._warned:
                log.warning("can't read media players over D-Bus: %s", e)
                self._warned = True
            self._conn = None   # reconnect on the next poll
            return {"type": "media", "active": False}, None
        player = pick_player(players, self._last_bus)
        self._player = player
        if player is not None:
            self._last_bus = player["bus"]

        new_frame = None
        key = (player["title"], player["artist"], player["album"], player["art"]) if player else None
        if key != self._thumb_key:
            self._thumb_key = key
            self._art_id, self._art_frame = 0, None
            if player and player["art"]:
                try:
                    raw = read_art(player["art"])
                    if raw:
                        art_id = (zlib.crc32(raw) & 0x7FFFFFFF) or 1
                        self._art_frame = to_rgb565_frame(art_id, raw)
                        self._art_id = art_id
                        new_frame = self._art_frame
                except Exception as e:
                    log.info("could not read cover art: %s", e)
        return build_message(player, self._art_id), new_frame

    def _command(self, cmd: str, value: int):
        from jeepney import DBusAddress, new_method_call

        player = self._player
        if player is None or self._conn is None:
            return
        addr = DBusAddress(OBJECT_PATH, bus_name=player["bus"], interface=PLAYER_IFACE)
        if cmd == "toggle":
            self._call(new_method_call(addr, "PlayPause"))
        elif cmd == "next":
            self._call(new_method_call(addr, "Next"))
        elif cmd == "prev":
            self._call(new_method_call(addr, "Previous"))
        elif cmd == "seek" and player["trackid"]:
            # SetPosition takes the track's object path and microseconds.
            self._call(new_method_call(addr, "SetPosition", "ox", (player["trackid"], int(value) * 1_000_000)))

    # ---- the same calls as media.Media -----------------------------------------

    async def snapshot(self) -> tuple[dict, bytes | None]:
        return await self._run(self._snapshot)

    def current_art(self) -> bytes | None:
        return self._art_frame

    async def command(self, cmd: str, value: int = 0):
        try:
            await self._run(self._command, cmd, value)
        except Exception as e:
            log.info("media command %s failed: %s", cmd, e)

