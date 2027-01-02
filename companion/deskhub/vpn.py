"""Stats page, VPN view: who is connected to the lab's WireGuard servers.

Everything comes from ORBIIT's data.json, which Lab already reads every minute, so
there is no login of its own. The board gets numbers, the last 24 hours and the
device list as a message, and the map as a picture (it can't draw one itself):

    "VPM1" | u16 w | u16 h | w*h RGB565 LE

The map's satellite layers come from ORBIIT too (/kaart/*.jpg) and stay on disk
(~/.cache/deskhub/vpn-map). A tap on the map switches the area: the board sends
{"type":"vpn","cmd":"map"}. Locations are ORBIIT's guess from the IP address,
accurate to the city at best.
"""
import logging
import math
import os
import pathlib
import struct
import time

import httpx
from PIL import Image, ImageDraw, ImageFont

from .ha_map import cache_dir, pack565
from .lab import latin
from .pages import nav_position
from .text import ascii_fold

log = logging.getLogger(__name__)

STALE_S = 180            # ORBIIT silent this long: say so instead of showing old numbers
MAX_PEERS = 12           # HUB_VPN_PEERS
LAYER_DAYS = 7
LAYER_RETRY_S = 600

MERC = 20037508.34       # half the world's width in Web Mercator metres
# ORBIIT's layers, coarse to fine: file, (west, south, east, north) in Web Mercator
# metres, and the metres per pixel up to which the layer is worth drawing.
LAYERS = [("maailm", (-20037508, -9500000, 20037508, 18600000), 1e9),
          ("euroopa", (-2800000, 4000000, 5000000, 11400000), 40000),
          ("baltikum", (1560000, 7200000, 3780000, 9150000), 4500),
          ("tallinn", (2660000, 8180000, 2850000, 8370000), 420)]
# Areas a tap goes through: name, centre (lat, lon; None = home), width in metres.
VIEWS = [("Auto", None, 0), ("City", None, 64000), ("Region", None, 1400000),
         ("Europe", (54.0, 13.0), 5600000), ("World", (22.0, 10.0), 40000000)]

BG = (0x0D, 0x0E, 0x11)          # COL_BG: the picture's rounded corners
SEA = (0x16, 0x29, 0x4C)
TEXT, MUTED = (0xF3, 0xF4, 0xF6), (0xB4, 0xBA, 0xC6)
DOWN = (0x6C, 0xB4, 0xFF)        # COL_ACCENT2
GOOD = (0x3D, 0xD6, 0x8C)        # COL_GOOD
CHIP = (130, 44)                 # the board's area button, top right: no labels there
# The board's own font, when the companion runs from the repo.
INTER = pathlib.Path(__file__).resolve().parents[2] / "firmware" / "main" / "fonts" / "Inter-Medium.ttf"
PROBLEMS = {"down": "Down", "auth": "Auth failed", "conf": "Misconfigured", "rate": "Rate limited"}


# ---- numbers as text ------------------------------------------------------------

def rate(bits: float) -> str:
    """Bits per second, as internet providers count."""
    if bits >= 1e6:
        return f"{bits / 1e6:.{0 if bits >= 1e8 else 1}f} Mb/s"
    return f"{bits / 1000:.0f} kb/s" if bits >= 1000 else "0 kb/s"


def size(n: float) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1000 and i < 4:
        n /= 1024
        i += 1
    return f"{n:.1f} {units[i]}" if i and n < 100 else f"{n:.0f} {units[i]}"


def ago(ts: float | None, now: float) -> str:
    if not ts:
        return "never"
    s = max(0, now - ts)
    return (f"{s / 60:.0f} min ago" if s < 5400 else f"{s / 3600:.0f} h ago" if s < 172800
            else f"{s / 86400:.0f} d ago")


def place(peer: dict) -> str:
    loc = peer.get("loc")
    if not loc:
        return "Connected"
    if loc.get("home"):
        return "Home network"
    where = ", ".join(x for x in (loc.get("city"), loc.get("cc")) if x)
    return " · ".join(x for x in (where, loc.get("net")) if x) or "Connected"


# ---- the map --------------------------------------------------------------------

def merc(lat: float, lon: float) -> tuple[float, float]:
    lat = max(-80.0, min(80.0, lat))
    return lon * MERC / 180, math.log(math.tan((90 + lat) * math.pi / 360)) / math.pi * MERC


def target(view: int, home, points, w: int, h: int) -> tuple[float, float, float]:
    """Centre (Web Mercator) and metres per pixel. Auto fits home and every device."""
    _, centre, width = VIEWS[view]
    if centre:
        x, y = merc(*centre)
    elif width and home:
        x, y = home
    else:
        pts = ([home] if home else []) + points
        if not pts:
            return target(len(VIEWS) - 1, home, points, w, h)
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        mpp = max(64000 * 0.6 / h, (x1 - x0) * 1.5 / w, (y1 - y0) * 1.8 / h)
        width = mpp * h / 0.6
    mpp = min(2 * MERC / w, max(width / w, width * 0.6 / h))
    edge = MERC - w / 2 * mpp
    return max(-edge, min(edge, x)), y, mpp


def needed(x: float, y: float, mpp: float, w: int, h: int, have) -> list[int]:
    """Indexes of LAYERS to draw, coarse first. Layers under one that covers the
    whole picture are left out. have(i) says whether the layer can be read."""
    v = (x - w / 2 * mpp, y - h / 2 * mpp, x + w / 2 * mpp, y + h / 2 * mpp)
    out = []
    for i in range(len(LAYERS) - 1, -1, -1):
        _, b, finest = LAYERS[i]
        if mpp > finest or v[0] >= b[2] or v[2] <= b[0] or v[1] >= b[3] or v[3] <= b[1]:
            continue
        if not have(i):
            continue
        out.insert(0, i)
        if v[0] >= b[0] - mpp and v[1] >= b[1] and v[2] <= b[2] + mpp and v[3] <= b[3]:
            break
    return out


def group(home, devices, at) -> list[dict]:
    """Markers: devices that would overlap on the picture become one, and devices on
    the home network belong to the house. Each marker stays at its true place."""
    out = [{"home": True, "p": home, "names": [], "busy": False}] if home else []
    for d in devices:
        g = out[0] if home and d["home"] else None
        if g is None:
            px = at(d["p"])
            g = next((o for o in out if math.dist(at(o["p"]), px) < 26), None)
        if g is None:
            out.append(g := {"home": False, "p": d["p"], "names": [], "busy": False})
        g["names"].append(d["n"])
        g["busy"] = g["busy"] or d["busy"]
    return out


def label_font(px: int):
    """The font for the map's labels, and a function that keeps what it can draw:
    Pillow's own font has no ä, õ or ü."""
    try:
        return ImageFont.truetype(str(INTER), px), str
    except OSError:
        return ImageFont.load_default(size=px), ascii_fold


def draw(view: int, home, devices: list[dict], layer, have, w: int, h: int) -> Image.Image:
    """layer(i) opens LAYERS[i]'s picture; home and devices[]["p"] are Web Mercator."""
    x, y, mpp = target(view, home, [d["p"] for d in devices], w, h)
    west, north = x - w / 2 * mpp, y + h / 2 * mpp
    im = Image.new("RGB", (w, h), SEA)
    for i in needed(x, y, mpp, w, h, have):
        b = LAYERS[i][1]
        x0, x1 = max(west, b[0]), min(west + w * mpp, b[2])
        y0, y1 = max(north - h * mpp, b[1]), min(north, b[3])
        box = (round((x0 - west) / mpp), round((north - y1) / mpp), round((x1 - west) / mpp), round((north - y0) / mpp))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        with layer(i) as src:
            sx, sy = src.width / (b[2] - b[0]), src.height / (b[3] - b[1])
            part = src.convert("RGB").resize(
                (box[2] - box[0], box[3] - box[1]), Image.Resampling.LANCZOS,
                box=((x0 - b[0]) * sx, (b[3] - y1) * sy, (x1 - b[0]) * sx, (b[3] - y0) * sy))
        im.paste(part, box[:2])
    im = Image.blend(im, Image.new("RGB", (w, h), (9, 14, 32)), 0.34)   # quieter, so the markers stand out

    # Lines, markers and labels at twice the size, then halved: smooth edges.
    q = 2
    over = Image.new("RGBA", (w * q, h * q), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    (font, plain), (small, _) = label_font(13 * q), label_font(10 * q)

    def at(p):
        return (p[0] - west) / mpp, (north - p[1]) / mpp

    marks = group(home, devices, at)
    for m in marks:
        if m["home"] or not home:
            continue
        (ax, ay), (bx, by) = at(home), at(m["p"])
        lift = min(50, 8 + math.dist((ax, ay), (bx, by)) * 0.22)
        line = []
        for k in range(41):
            t = k / 40
            line.append(((ax + (bx - ax) * t) * q, (ay + (by - ay) * t - lift * math.sin(math.pi * t)) * q))
        d.line(line, fill=(10, 16, 34, 220), width=6 * q, joint="curve")
        d.line(line, fill=DOWN + (255 if m["busy"] else 130,), width=(3 if m["busy"] else 2) * q, joint="curve")

    taken = [(w - CHIP[0], 0, w, CHIP[1]), (w - 165, h - 18, w, h)]
    for m in marks:
        cx, cy = at(m["p"])
        taken.append((cx - 13, cy - 13, cx + 13, cy + 13))
    for m in marks:
        cx, cy = at(m["p"])
        r, n = (13 if m["home"] else 11), len(m["names"])
        if not (-r < cx < w + r and -r < cy < h + r):
            continue
        d.ellipse([v * q for v in (cx - r, cy - r, cx + r, cy + r)], outline=(GOOD if n else (0x9A, 0xA0, 0xAA)) + (255,),
                  width=2 * q, fill=(0x16, 0x18, 0x1D, 255))
        if m["home"]:
            d.polygon([(cx * q + a * q, cy * q + b * q) for a, b in ((-7, 0), (0, -7), (7, 0))], fill=TEXT + (255,))
            d.rectangle([v * q for v in (cx - 5, cy, cx + 5, cy + 6)], fill=TEXT + (255,))
        elif n > 1:
            d.text((cx * q, cy * q), str(n), font=font, fill=TEXT + (255,), anchor="mm")
        else:
            d.ellipse([v * q for v in (cx - 4, cy - 4, cx + 4, cy + 4)], fill=GOOD + (255,))
        if not n:
            continue
        text = ", ".join(plain(latin(x, 18)) for x in m["names"][:2]) + (f" +{n - 2}" if n > 2 else "")
        lw, lh = d.textlength(text, font=font) / q + 12, 20
        spots = [(cx - lw / 2, cy + r + 4), (cx + r + 4, cy - lh / 2), (cx - r - 4 - lw, cy - lh / 2), (cx - lw / 2, cy - r - 4 - lh)]

        def free(s):
            a = (s[0], s[1], s[0] + lw, s[1] + lh)
            return a[0] > 3 and a[2] < w - 3 and a[1] > 3 and a[3] < h - 3 and not any(
                a[0] < o[2] and a[2] > o[0] and a[1] < o[3] and a[3] > o[1] for o in taken)

        lx, ly = next((s for s in spots if free(s)), spots[0])
        lx, ly = max(3, min(w - 3 - lw, lx)), max(3, min(h - 3 - lh, ly))
        taken.append((lx, ly, lx + lw, ly + lh))
        d.rounded_rectangle([v * q for v in (lx, ly, lx + lw, ly + lh)], radius=6 * q, fill=(13, 14, 17, 215))
        d.text(((lx + lw / 2) * q, (ly + lh / 2) * q), text, font=font, fill=TEXT + (255,), anchor="mm")

    credit = "NASA · EOxCloudless · DB-IP"   # in full in the README
    tw = d.textlength(plain(credit), font=small) / q
    d.rectangle([v * q for v in (w - tw - 16, h - 15, w, h)], fill=(0, 0, 0, 150))
    d.text(((w - 12) * q, (h - 7.5) * q), plain(credit), font=small, fill=MUTED + (255,), anchor="rm")
    im = Image.alpha_composite(im.convert("RGBA"), over.resize((w, h), Image.Resampling.LANCZOS))

    mask = Image.new("L", (w * q, h * q), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * q - 1, h * q - 1), radius=16 * q, fill=255)
    return Image.composite(im.convert("RGB"), Image.new("RGB", (w, h), BG), mask.resize((w, h), Image.Resampling.LANCZOS))


def frame(im: Image.Image) -> bytes:
    return b"VPM1" + struct.pack("<HH", im.width, im.height) + pack565(im)


# ---- the view -------------------------------------------------------------------

class Vpn:
    def __init__(self, lab, cfg: dict, clock=time.monotonic, folder=None):
        self.lab = lab
        self.enabled = bool(lab.orbiit)
        self.msg: dict | None = None
        # The room the board's layout leaves for the map, see ui_vpn.c.
        self.map_size = (528, 144) if nav_position(cfg) == "bottom" else (440, 196)
        self.view = 0
        self.folder = folder or cache_dir().parent / "vpn-map"
        self._clock = clock
        self._missing: dict[int, float] = {}   # layer -> when reading it last failed
        self._key = None
        self._frame: bytes | None = None
        self._new = False

    def poll(self) -> dict | None:
        """Lab keeps the last data.json, so this costs no request (except map layers)."""
        d = self.lab.data
        if d is None or not isinstance(d.get("vpn"), dict):
            return None       # no VPN in this ORBIIT: the board keeps the view hidden
        if self._clock() - self.lab.data_at > STALE_S:
            msg = {"type": "vpn", "note": "ORBIIT doesn't answer"}
        else:
            msg = self._message(d["vpn"], time.time())
            try:
                self._map(d["vpn"])
            except (OSError, ValueError) as e:
                log.warning("vpn map: %s", e)
        if msg == self.msg:
            return None
        self.msg = msg
        return msg

    def command(self, cmd: str):
        if cmd == "map":
            self.view = (self.view + 1) % len(VIEWS)

    def take_frames(self) -> list[bytes]:
        """The map, if it changed since the last call."""
        new, self._new = self._new, False
        return [self._frame] if new and self._frame else []

    def all_frames(self) -> list[bytes]:
        return [self._frame] if self._frame else []

    def _message(self, v: dict, now: float) -> dict:
        servers = v.get("servers") or []
        rows = [{"n": latin(s.get("n", "?"), 27), "s": latin(PROBLEMS[s["state"]], 39), "a": "", "b": "", "st": "bad"}
                for s in [{"n": v.get("name", "VPN"), "state": v.get("state")}] + servers if s.get("state") in PROBLEMS]
        several = len(servers) > 1
        peers = [(p, s) for s in servers for p in s.get("peers") or []]
        on = [(p, s) for p, s in peers if p.get("on")]
        off = sorted(((p, s) for p, s in peers if not p.get("on")), key=lambda x: -(x[0].get("hs") or 0))
        on.sort(key=lambda x: -(x[0]["d"] + x[0]["u"]))
        rows += [{"n": latin(p["n"], 27), "s": latin(place(p), 39), "a": rate(p["d"]), "b": rate(p["u"]), "st": "on"}
                 for p, _ in on]
        rows += [{"n": latin(p["n"], 27), "s": latin(s["n"] if several else "Not connected", 39),
                  "a": ago(p.get("hs"), now), "b": "", "st": ""} for p, s in off]
        if len(rows) > MAX_PEERS:
            rows = rows[:MAX_PEERS - 1] + [{"n": f"+{len(rows) - MAX_PEERS + 1} more", "s": "See ORBIIT", "a": "", "b": "", "st": ""}]

        series = [s["series"]["h24"] for s in servers if s.get("series")]
        pairs = [(sum(x["d"][i] for x in series), sum(x["u"][i] for x in series))
                 for i in range(min((len(x["d"]) for x in series), default=0))]
        top = max((a + b for a, b in pairs), default=0) or 1
        down, up = sum(p["h24"][0] for p, _ in peers), sum(p["h24"][1] for p, _ in peers)
        return {"type": "vpn", "note": "", "view": VIEWS[self.view][0],
                "stats": [{"l": "CONNECTED", "v": f"{len(on)} / {len(peers)}"},
                          {"l": "DOWNLOAD", "v": rate(sum(p["d"] for p, _ in on))},
                          {"l": "UPLOAD", "v": rate(sum(p["u"] for p, _ in on))},
                          {"l": "LAST 24 H", "v": size(down + up)}],
                "down": size(down), "up": size(up),
                # Shares of the tallest bar, 0..1000: bytes don't fit the board's numbers.
                "hist": [[math.ceil(a * 1000 / top), math.ceil(b * 1000 / top)] for a, b in pairs],
                "peers": rows}

    def _map(self, v: dict):
        w, h = self.map_size
        k = v.get("home") or {}
        home = merc(float(k["lat"]), float(k["lon"])) if k.get("lat") is not None and k.get("lon") is not None else None
        devices = []
        for s in v.get("servers") or []:
            for p in s.get("peers") or []:
                loc = p.get("loc") or {}
                if p.get("on") and loc.get("lat") is not None and loc.get("lon") is not None:
                    devices.append({"n": p["n"], "p": merc(float(loc["lat"]), float(loc["lon"])),
                                    "home": bool(loc.get("home")), "busy": p["d"] + p["u"] >= 100_000})
        x, y, mpp = target(self.view, home, [d["p"] for d in devices], w, h)
        layers = needed(x, y, mpp, w, h, self._have)
        key = (self.view, home, layers, [tuple(sorted(d.items())) for d in devices])
        if key == self._key:
            return
        self._frame = frame(draw(self.view, home, devices, lambda i: Image.open(self._path(i)), self._have, w, h))
        self._key, self._new = key, True

    def _path(self, i: int):
        return self.folder / f"{LAYERS[i][0]}.jpg"

    def _have(self, i: int) -> bool:
        """The layer's file is on disk and not too old; fetched from ORBIIT when it isn't."""
        path = self._path(i)
        there = path.exists()
        if there and time.time() - path.stat().st_mtime < LAYER_DAYS * 86400:
            return True
        if self._clock() - self._missing.get(i, -math.inf) < LAYER_RETRY_S:
            return there
        try:
            r = self.lab.orbiit_get(f"/kaart/{path.name}")
            part = path.with_suffix(".part")
            path.parent.mkdir(parents=True, exist_ok=True)
            part.write_bytes(r.content)
            with Image.open(part) as im:
                im.load()            # a login page or a cut download is not a map
            os.replace(part, path)
            self._missing.pop(i, None)
            return True
        except (httpx.HTTPError, OSError, RuntimeError, SyntaxError) as e:
            log.info("vpn map layer %s: %s", path.name, e)
            self._missing[i] = self._clock()
            return there
