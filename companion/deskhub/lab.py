"""The lab pages: Home Assistant tiles, the lab's health (ORBIIT + Pi-hole) and the
living-room LED panel mirror. Passwords come from the keyring (deskhub-secrets).

config.toml:

    [homeassistant]
    url = "http://192.168.1.90"
    [[homeassistant.tiles]]
    entity = "light.kontori_lamp"
    label = "Office lamp"            # optional, else HA's name
    icon = "lightbulb"               # optional, else by the entity's kind

    [lab]
    orbiit = "https://orbiit.home"
    pihole = "http://192.168.1.10"

    [mirror]
    url = "http://192.168.1.105:8090/kaader"
"""
import logging
import ssl
import struct
import time

import httpx

from .secrets_cli import get as secret
from .text import ascii_fold

log = logging.getLogger(__name__)

GOOD, BAD, WARN, ACCENT, INFO = "#3dd68c", "#ff6b6b", "#ffb224", "#ffb224", "#5b9bf0"


def latin(s: str, limit: int) -> str:
    """Keep what the board's Latin-1 font can draw (ä, õ, ö, ü...), fold the rest.
    The limit is in bytes: the board's fields are 24 bytes of UTF-8."""
    out = "".join(c if ord(c) < 0x100 else ascii_fold(c) for c in str(s))
    while len(out.encode()) > limit:
        out = out[:-1]
    return out


def _tile(label, value, icon, on=False, color=ACCENT, tap=False) -> dict:
    return {"label": latin(label, 23), "value": latin(value, 23), "icon": icon,
            "on": bool(on), "color": color, "tap": bool(tap)}


# ---- Home Assistant -----------------------------------------------------------

TOGGLE_DOMAINS = {"light", "switch", "media_player", "fan", "input_boolean"}
DEFAULT_ICONS = {"light": "lightbulb", "switch": "power_settings_new", "media_player": "tv",
                 "person": "person", "sensor": "sensors", "fan": "settings"}
OFF_STATES = {"off", "unavailable", "unknown", "standby", "closed", "not_home"}


class HomeAssistant:
    def __init__(self, cfg: dict):
        ha = cfg.get("homeassistant") or {}
        self.url = str(ha.get("url", "http://homeassistant.local:8123")).rstrip("/")
        self.tiles = [t for t in ha.get("tiles") or [] if isinstance(t, dict) and t.get("entity")][:12]
        self.msg = None

    @property
    def enabled(self) -> bool:
        return bool(self.tiles)

    def _headers(self):
        token = secret("homeassistant", "token")
        if not token:
            raise RuntimeError("no Home Assistant token: uv run deskhub-secrets set homeassistant")
        return {"Authorization": f"Bearer {token}"}

    def _tile_for(self, conf: dict, st: dict | None) -> dict:
        entity = conf["entity"]
        domain = entity.split(".")[0]
        attrs = (st or {}).get("attributes") or {}
        label = conf.get("label") or attrs.get("friendly_name") or entity
        state = (st or {}).get("state", "unavailable")
        icon = conf.get("icon")
        if domain == "binary_sensor":
            cls = attrs.get("device_class", "")
            is_open = state == "on"
            value = {"door": "Open", "window": "Open", "opening": "Open"}.get(cls, "On") if is_open else \
                    {"door": "Closed", "window": "Closed", "opening": "Closed"}.get(cls, "Off")
            if state in ("unavailable", "unknown"):
                value = "Unavailable"
            icon = icon or ("door_front" if cls == "door" else "window" if cls == "window" else "sensors")
            return _tile(label, value, icon, on=is_open, color=WARN)
        if domain == "person":
            home = state == "home"
            value = "Home" if home else "Away" if state == "not_home" else state.replace("_", " ").title()
            return _tile(label, value, icon or ("person" if home else "person_off"), on=home, color=GOOD)
        if domain == "sensor":
            unit = attrs.get("unit_of_measurement", "")
            try:
                num = float(state)
                value = f"{num:.3f}".rstrip("0").rstrip(".") if abs(num) < 10 else f"{num:.1f}".rstrip("0").rstrip(".")
            except ValueError:
                value = state
            return _tile(label, f"{value} {unit}".strip(), icon or "sensors", on=False, color=INFO)
        on = state not in OFF_STATES
        value = {"on": "On", "off": "Off", "playing": "Playing", "paused": "Paused", "idle": "On"}.get(
            state, state.replace("_", " ").title())
        return _tile(label, value, icon or DEFAULT_ICONS.get(domain, "settings"), on=on, color=ACCENT,
                     tap=domain in TOGGLE_DOMAINS)

    def poll(self) -> dict | None:
        """The panel message, or None when it didn't change."""
        headers = self._headers()
        tiles = []
        with httpx.Client(timeout=8, headers=headers) as c:
            for conf in self.tiles:
                r = c.get(f"{self.url}/api/states/{conf['entity']}")
                tiles.append(self._tile_for(conf, r.json() if r.status_code == 200 else None))
        msg = {"type": "panel", "page": "ha", "tiles": tiles}
        if msg == self.msg:
            return None
        self.msg = msg
        return msg

    def tap(self, i: int):
        if not 0 <= i < len(self.tiles):
            return
        entity = self.tiles[i]["entity"]
        domain = entity.split(".")[0]
        if domain not in TOGGLE_DOMAINS:
            return
        log.info("home assistant: toggle %s", entity)
        httpx.post(f"{self.url}/api/services/{domain}/toggle", headers=self._headers(),
                   json={"entity_id": entity}, timeout=8).raise_for_status()


# ---- Lab: ORBIIT and Pi-hole ----------------------------------------------------

STATE_LABELS = {"down": "Down", "auth": "Auth failed", "conf": "Misconfigured", "warn": "Warning",
                "rate": "Rate limited"}


class Lab:
    def __init__(self, cfg: dict):
        lab = cfg.get("lab") or {}
        self.orbiit = str(lab.get("orbiit", "")).rstrip("/")
        self.pihole = str(lab.get("pihole", "")).rstrip("/")
        self.msg = None
        self._orbiit = None      # httpx client with the session cookie
        self._sid = ""

    @property
    def enabled(self) -> bool:
        return bool(self.orbiit or self.pihole)

    def _orbiit_data(self) -> dict:
        if self._orbiit is None:
            # orbiit.home's certificate comes from the lab's own CA, which the
            # system trusts (httpx's bundled list doesn't know it).
            self._orbiit = httpx.Client(verify=ssl.create_default_context(), timeout=10)
        r = self._orbiit.get(f"{self.orbiit}/data.json")
        if r.status_code == 401:
            user, pw = secret("orbiit", "username"), secret("orbiit", "password")
            if not pw:
                raise RuntimeError("no ORBIIT login: uv run deskhub-secrets set orbiit")
            self._orbiit.post(f"{self.orbiit}/login", data={"username": user, "password": pw, "next": "/"})
            r = self._orbiit.get(f"{self.orbiit}/data.json")
        r.raise_for_status()
        return r.json()

    def _orbiit_tiles(self) -> list[dict]:
        try:
            d = self._orbiit_data()
        except Exception as e:
            log.info("lab: ORBIIT: %s", e)
            return [_tile("ORBIIT", "Unreachable", "error", on=True, color=BAD)]
        problems, ok = [], 0
        for g in d.get("groups") or []:
            for it in g.get("items") or []:
                things = [it] + list(it.get("nodes") or [])
                for t in things:
                    st = t.get("state")
                    if st in STATE_LABELS:
                        problems.append((t.get("n", "?"), st))
                    elif t is it:
                        ok += 1
        for h in (d.get("storage") or {}).get("items") or []:
            if h.get("state") == "down":
                problems.append((f"{h.get('name')} ({h.get('node')})", "down"))
        bad = [p for p in problems if p[1] != "warn"]
        tiles = [_tile("Services", f"{ok} OK" if not bad else f"{len(bad)} broken", "check_circle" if not bad else "error",
                       on=True, color=GOOD if not bad else BAD)]
        for name, st in problems[:7]:
            tiles.append(_tile(name, STATE_LABELS[st], "warning" if st == "warn" else "error", on=True,
                               color=WARN if st == "warn" else BAD))
        return tiles

    def _pihole_get(self, path: str) -> dict:
        for _ in range(2):
            if not self._sid:
                pw = secret("pihole", "password")
                if not pw:
                    raise RuntimeError("no Pi-hole password: uv run deskhub-secrets set pihole")
                r = httpx.post(f"{self.pihole}/api/auth", json={"password": pw}, timeout=8)
                sess = r.json().get("session") or {}
                if not sess.get("valid"):
                    raise RuntimeError(f"Pi-hole: {sess.get('message', 'login refused')}")
                self._sid = sess["sid"]
            r = httpx.get(f"{self.pihole}{path}", headers={"X-FTL-SID": self._sid}, timeout=8)
            if r.status_code == 401:
                self._sid = ""
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError("Pi-hole: session refused")

    def _pihole_tiles(self) -> list[dict]:
        try:
            s = self._pihole_get("/api/stats/summary")
            blocking = self._pihole_get("/api/dns/blocking").get("blocking", "")
        except Exception as e:
            log.info("lab: Pi-hole: %s", e)
            msg = "Wrong password" if "password" in str(e) else "Unreachable"
            return [_tile("Pi-hole", msg, "shield", on=True, color=BAD)]
        q = s.get("queries") or {}
        on = blocking == "enabled"
        return [
            _tile("Pi-hole", "Blocking" if on else blocking.title() or "?", "shield", on=True, color=GOOD if on else BAD),
            _tile("Blocked today", f"{q.get('percent_blocked', 0):.1f} %", "block", on=False, color=INFO),
            _tile("DNS queries today", f"{q.get('total', 0):,}", "dns", on=False, color=INFO),
        ]

    def poll(self) -> dict | None:
        tiles = (self._orbiit_tiles() if self.orbiit else []) + (self._pihole_tiles() if self.pihole else [])
        msg = {"type": "panel", "page": "lab", "tiles": tiles[:12]}
        if msg == self.msg:
            return None
        self.msg = msg
        return msg


# ---- Living-room panel mirror ---------------------------------------------------

class Mirror:
    """Fetches the LED panel's current frame: u16 w | u16 h | w*h RGB888."""

    def __init__(self, cfg: dict):
        self.url = str((cfg.get("mirror") or {}).get("url", ""))
        self._client = None
        self._last = b""

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    def frame(self) -> bytes | None:
        """The board's MIR1 frame, or None when nothing changed."""
        if self._client is None:
            self._client = httpx.Client(timeout=2)
        raw = self._client.get(self.url).content
        if raw == self._last or len(raw) < 4:
            return None
        self._last = raw
        w, h = struct.unpack("<HH", raw[:4])
        px = raw[4:4 + w * h * 3]
        out = bytearray(w * h * 2)
        for j, i in enumerate(range(0, len(px), 3)):
            v = ((px[i] & 0xF8) << 8) | ((px[i + 1] & 0xFC) << 3) | (px[i + 2] >> 3)
            out[2 * j] = v & 0xFF
            out[2 * j + 1] = v >> 8
        return b"MIR1" + struct.pack("<HH", w, h) + bytes(out)

    def forget(self):
        self._last = b""
