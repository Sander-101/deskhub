"""The Apps page: [[apps]] tiles that open a program or a website, with real logos.

Each entry in config.toml:

    [[apps]]
    label = "GitHub"
    target = "https://github.com"    # a URL opens in the browser, anything else runs
    logo = "~/pictures/github.png"   # optional: a file or an https:// URL
    color = "#24292f"                # optional: the press tint
    icon = "code"                    # optional: shown until (or if no) logo arrives

Without `logo` the companion looks for one itself: a program's icon from the desktop's
icon theme (Linux), or a website's apple-touch-icon.png. Downloaded logos are kept in
~/.cache/deskhub/logos, so each one is fetched once.
"""
import hashlib
import io
import logging
import os
import pathlib
import shlex
import struct
import sys
from urllib.parse import urlparse

from PIL import Image

from .text import ascii_fold

log = logging.getLogger(__name__)

MAX_APPS = 16
CACHE = pathlib.Path(os.environ.get("XDG_CACHE_HOME") or pathlib.Path.home() / ".cache") / "deskhub" / "logos"
ICON_DIRS = [pathlib.Path(p) for p in ("~/.local/share/icons/hicolor", "/usr/share/icons/hicolor")]
ICON_SIZES = ("512x512", "256x256", "192x192", "128x128", "96x96", "64x64", "48x48")
APP_DIRS = [pathlib.Path(p).expanduser() for p in
            ("~/.local/share/applications", "/usr/share/applications", "/var/lib/flatpak/exports/share/applications")]


def is_url(target: str) -> bool:
    return target.startswith(("http://", "https://"))


def load_apps(cfg: dict) -> list[dict]:
    apps = []
    for a in (cfg.get("apps") or [])[:MAX_APPS]:
        if not isinstance(a, dict) or not str(a.get("target", "")).strip():
            continue
        target = str(a["target"]).strip()
        apps.append({
            "label": ascii_fold(str(a.get("label", "")), 30),
            "target": target,
            "action": "open" if is_url(target) else "run",
            "logo": str(a.get("logo", "")).strip(),
            "color": str(a.get("color", "#2b2f3a")),
            "icon": str(a.get("icon", "public" if is_url(target) else "apps")),
        })
    return apps


def apps_message(apps: list[dict]) -> dict:
    return {"type": "apps", "tiles": [{k: a[k] for k in ("label", "icon", "color")} for a in apps]}


def logo_size(n: int) -> int:
    """Logo side in pixels. The apps are a strip on the Shortcuts page now, so one size."""
    return 64   # a strip of up to 6 tiles (102 px wide) on top of the Shortcuts page


def _desktop_icon_name(program: str) -> str:
    """The Icon= of the .desktop file that runs `program`, else the program's name."""
    name = pathlib.Path(program).name
    for d in APP_DIRS:
        f = d / f"{name}.desktop"
        if f.is_file():
            for line in f.read_text(errors="replace").splitlines():
                if line.startswith("Icon="):
                    return line[5:].strip()
    return name


def find_icon_file(program: str) -> pathlib.Path | None:
    """A PNG for a program from the icon theme (Linux only)."""
    if not sys.platform.startswith("linux"):
        return None
    icon = _desktop_icon_name(program)
    if icon.startswith("/") and pathlib.Path(icon).is_file():
        return pathlib.Path(icon)
    for name in dict.fromkeys((icon, pathlib.Path(program).name)):
        for base in ICON_DIRS:
            for size in ICON_SIZES:
                f = base.expanduser() / size / "apps" / f"{name}.png"
                if f.is_file():
                    return f
        f = pathlib.Path("/usr/share/pixmaps") / f"{name}.png"
        if f.is_file():
            return f
    return None


def _fetch(url: str) -> bytes:
    """Download a logo once; later calls read the cache."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / hashlib.sha256(url.encode()).hexdigest()[:16]
    if f.is_file():
        return f.read_bytes()
    import httpx

    r = httpx.get(url, follow_redirects=True, timeout=10, headers={"User-Agent": "Mozilla/5.0 (deskhub)"})
    r.raise_for_status()
    f.write_bytes(r.content)
    return r.content


def logo_bytes(app: dict) -> bytes | None:
    """The raw image for an app's logo, or None to keep the fallback icon."""
    src = app["logo"]
    if src:
        if is_url(src):
            return _fetch(src)
        return pathlib.Path(os.path.expandvars(os.path.expanduser(src))).read_bytes()
    if app["action"] == "run":
        program = shlex.split(app["target"])[0]
        f = find_icon_file(program)
        return f.read_bytes() if f else None
    host = urlparse(app["target"]).hostname or ""
    if host.endswith((".home", ".lan", ".local")):   # a lab page: no public icon to guess
        return None
    return _fetch(f"https://{host}/apple-touch-icon.png")


def logo_frame(index: int, raw: bytes, size: int) -> bytes:
    """Fit the image into size x size (transparent margin) and pack it as the hub's
    APP1 frame: magic | u32 index | u16 w | u16 h | RGB565 LE | alpha."""
    im = Image.open(io.BytesIO(raw))
    if getattr(im, "n_frames", 1) > 1 or im.format == "ICO":
        im.seek(0)
        if im.format == "ICO":   # the biggest icon in the file
            im.size = max(im.ico.sizes())
    im = im.convert("RGBA")
    im.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    px = canvas.tobytes()
    rgb = bytearray(size * size * 2)
    alpha = bytearray(size * size)
    for j, i in enumerate(range(0, len(px), 4)):
        v = ((px[i] & 0xF8) << 8) | ((px[i + 1] & 0xFC) << 3) | (px[i + 2] >> 3)
        rgb[2 * j] = v & 0xFF
        rgb[2 * j + 1] = v >> 8
        alpha[j] = px[i + 3]
    return b"APP1" + struct.pack("<IHH", index, size, size) + bytes(rgb) + bytes(alpha)


def logo_frames(apps: list[dict]) -> list[bytes]:
    """Every logo that could be found, ready to send. Slow (files, network): run it
    off the event loop."""
    out = []
    size = logo_size(len(apps))
    for i, a in enumerate(apps):
        try:
            raw = logo_bytes(a)
            if raw:
                out.append(logo_frame(i, raw, size))
        except Exception as e:
            log.info("app %r: no logo (%s), showing its icon", a["label"], e)
    return out
