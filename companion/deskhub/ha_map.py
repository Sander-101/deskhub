"""A map for a person tile on the Home Assistant page: where the phone is, and home
if it fits, like Home Assistant's own map.

The board can't fetch or draw a map, so the companion joins the map tiles into one
picture, draws the markers and sends it as a frame:

    "HAM1" | u8 tile index | u8 0 | u16 w | u16 h | w*h RGB565 LE

The tiles are OpenStreetMap's own (CARTO's dark ones need an API key since 2026),
turned dark here to suit the board. OSM's tile policy allows light use like this:
the requests name the app, and tiles stay on disk (~/.cache/deskhub/tiles) for a
month, so a person who stays put costs no requests. The credit is in the corner.
"""
import io
import logging
import math
import os
import pathlib
import struct
import time

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps

log = logging.getLogger(__name__)

W, H = 726, 200          # the person card's inner width, and what fits under the rows
TILE = 256
URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
AGENT = "DeskHub-companion/1.0"
CARD = (0x16, 0x18, 0x1D)   # COL_CARD: the rounded corners blend into the card
CACHE_DAYS = 30


def cache_dir() -> pathlib.Path:
    base = os.environ.get("XDG_CACHE_HOME") or (
        os.environ.get("LOCALAPPDATA") if os.name == "nt" else None) or pathlib.Path.home() / ".cache"
    return pathlib.Path(base) / "deskhub" / "tiles"


def darken(im: Image.Image) -> Image.Image:
    """OSM's light map made dark: colours inverted, then the hue turned back (water
    stays blue, parks green), then dimmed towards the card colour."""
    inv = ImageOps.invert(im.convert("RGB"))
    h, s, v = inv.convert("HSV").split()
    h = h.point(lambda x: (x + 128) % 256)
    s = s.point(lambda x: x * 6 // 10)
    out = Image.merge("HSV", (h, s, v)).convert("RGB")
    return Image.blend(out, Image.new("RGB", out.size, CARD), 0.25)


def world_px(lat: float, lon: float, z: int) -> tuple[float, float]:
    """Web Mercator: a point's pixel on the whole-world map at zoom z."""
    n = TILE * 2 ** z
    lat = max(-85.05, min(85.05, lat))
    x = (lon + 180) / 360 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def pick_view(person: tuple[float, float], home: tuple[float, float] | None) -> tuple[int, float, float]:
    """Zoom and centre: the person and home together when both fit at a useful zoom
    (a city, not a country), else the person alone at street level."""
    if home:
        for z in range(16, 10, -1):
            (x1, y1), (x2, y2) = world_px(*person, z), world_px(*home, z)
            if abs(x1 - x2) < W - 80 and abs(y1 - y2) < H - 60:
                if abs(x1 - x2) < 40 and abs(y1 - y2) < 40:
                    break   # practically the same spot: street level on the person
                return z, (x1 + x2) / 2, (y1 + y2) / 2
    x, y = world_px(*person, 15)
    return 15, x, y


class TileSource:
    def __init__(self, folder: pathlib.Path | None = None, client: httpx.Client | None = None):
        self.folder = folder or cache_dir()
        self.client = client

    def get(self, z: int, x: int, y: int) -> Image.Image:
        n = 2 ** z
        x %= n
        if not 0 <= y < n:
            return Image.new("RGB", (TILE, TILE), CARD)
        path = self.folder / str(z) / str(x) / f"{y}.png"
        try:
            if path.exists() and time.time() - path.stat().st_mtime < CACHE_DAYS * 86400:
                return darken(Image.open(path))
        except OSError:
            pass
        c = self.client or httpx.Client(timeout=10, headers={"User-Agent": AGENT})
        try:
            r = c.get(URL.format(z=z, x=x, y=y))
            r.raise_for_status()
            im = darken(Image.open(io.BytesIO(r.content)))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)
            return im
        except (httpx.HTTPError, OSError) as e:
            log.warning("map tile %s/%s/%s: %s", z, x, y, e)
            return Image.new("RGB", (TILE, TILE), CARD)
        finally:
            if c is not self.client:
                c.close()


def _hex(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def render(person: tuple[float, float], accuracy_m: float, home: tuple[float, float] | None,
           color: str, tiles: TileSource) -> Image.Image:
    z, cx, cy = pick_view(person, home)
    left, top = cx - W / 2, cy - H / 2
    im = Image.new("RGB", (W, H), CARD)
    for ty in range(int(top // TILE), int((top + H) // TILE) + 1):
        for tx in range(int(left // TILE), int((left + W) // TILE) + 1):
            im.paste(tiles.get(z, tx, ty), (round(tx * TILE - left), round(ty * TILE - top)))

    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    rgb = _hex(color)
    px, py = world_px(*person, z)
    px, py = px - left, py - top
    # The phone's accuracy: metres per pixel at this latitude and zoom.
    m_per_px = 156543.03 * math.cos(math.radians(person[0])) / 2 ** z
    r = accuracy_m / m_per_px if accuracy_m else 0
    if r > 10:
        d.ellipse((px - r, py - r, px + r, py + r), fill=rgb + (40,), outline=rgb + (120,))
    if home:
        hx, hy = world_px(*home, z)
        hx, hy = hx - left, hy - top
        if 0 <= hx < W and 0 <= hy < H:
            # A small house: a roof on a square, light grey on a dark disc.
            d.ellipse((hx - 13, hy - 13, hx + 13, hy + 13), fill=(0x26, 0x2A, 0x32, 255),
                      outline=(0x9A, 0xA0, 0xAA, 255), width=2)
            d.polygon([(hx - 7, hy - 1), (hx, hy - 8), (hx + 7, hy - 1)], fill=(0xF3, 0xF4, 0xF6, 255))
            d.rectangle((hx - 5, hy - 1, hx + 5, hy + 6), fill=(0xF3, 0xF4, 0xF6, 255))
    d.ellipse((px - 11, py - 11, px + 11, py + 11), fill=rgb + (255,), outline=(255, 255, 255, 255), width=3)

    # The credit OpenStreetMap asks for, bottom right.
    font = ImageFont.load_default(size=11)
    text = "© OpenStreetMap"
    tw = d.textlength(text, font=font)
    d.rectangle((W - tw - 10, H - 17, W, H), fill=(0, 0, 0, 150))
    d.text((W - tw - 5, H - 15), text, font=font, fill=(0x9A, 0xA0, 0xAA, 255))
    im = Image.alpha_composite(im.convert("RGBA"), over)

    # Rounded corners in the card's colour (the board shows the picture as it is).
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=12, fill=255)
    bg = Image.new("RGBA", (W, H), CARD + (255,))
    return Image.composite(im, bg, mask).convert("RGB")


def pack565(im: Image.Image) -> bytes:
    px = im.convert("RGB").tobytes()
    out = bytearray(len(px) // 3 * 2)
    j = 0
    for i in range(0, len(px), 3):
        v = ((px[i] & 0xF8) << 8) | ((px[i + 1] & 0xFC) << 3) | (px[i + 2] >> 3)
        out[j] = v & 0xFF
        out[j + 1] = v >> 8
        j += 2
    return bytes(out)


def frame(index: int, im: Image.Image) -> bytes:
    return b"HAM1" + struct.pack("<BBHH", index, 0, im.width, im.height) + pack565(im)
