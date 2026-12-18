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
import fnmatch
import hashlib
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
        tile = _tile(label, value, icon or DEFAULT_ICONS.get(domain, "settings"), on=on, color=ACCENT,
                     tap=domain in TOGGLE_DOMAINS)
        if domain == "light":
            # A tap opens the light's controls, like Home Assistant's own dialog.
            tile["detail"] = "light"
            bri = attrs.get("brightness")
            if on and bri:
                tile["value"] = f"{round(bri * 100 / 255)} %"
                tile["bri"] = round(bri * 100 / 255)
            if "color_temp" in (attrs.get("supported_color_modes") or []):
                tile["kmin"] = int(attrs.get("min_color_temp_kelvin") or 2000)
                tile["kmax"] = int(attrs.get("max_color_temp_kelvin") or 6500)
                if attrs.get("color_temp_kelvin"):
                    tile["k"] = int(attrs["color_temp_kelvin"])
        app = attrs.get("app_name") or ""
        if domain == "media_player" and on and app:
            # "com.github.damontecres.wholphin" -> "Wholphin"; "Spotify" stays.
            tile["value"] = latin(app.rsplit(".", 1)[-1].replace("_", " ").title() if "." in app else app, 23)
        if conf.get("remote"):
            tile["detail"] = "tv"   # a tap opens the remote
        return tile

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

    def set_light(self, i: int, values: dict):
        """From the light dialog: brightness_pct or color_temp_kelvin."""
        if not 0 <= i < len(self.tiles):
            return
        entity = self.tiles[i]["entity"]
        data = {"entity_id": entity}
        for k in ("brightness_pct", "color_temp_kelvin"):
            if k in values:
                data[k] = int(values[k])
        log.info("home assistant: %s %s", entity, {k: v for k, v in data.items() if k != "entity_id"})
        httpx.post(f"{self.url}/api/services/light/turn_on", headers=self._headers(), json=data,
                   timeout=8).raise_for_status()

    def key(self, i: int, key: str):
        """From the TV remote: an Android TV key (DPAD_UP, VOLUME_UP, ...) to the tile's remote."""
        if not 0 <= i < len(self.tiles) or not self.tiles[i].get("remote"):
            return
        if not key.replace("_", "").isalnum():
            return
        remote = self.tiles[i]["remote"]
        log.info("home assistant: %s key %s", remote, key)
        httpx.post(f"{self.url}/api/services/remote/send_command", headers=self._headers(),
                   json={"entity_id": remote, "command": key}, timeout=8).raise_for_status()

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


BROKEN = {"down": "Down", "auth": "Auth failed", "conf": "Misconfigured"}


def broken(msg: dict) -> dict[str, str]:
    """What is really broken in a Lab message, key -> text. Warnings and rate limits aren't."""
    out = {}
    for x in msg.get("nodes", []) + msg.get("services", []):
        if x.get("state") in BROKEN:
            out[x["n"]] = f"{x['n']}: {BROKEN[x['state']]}"
    for f in msg.get("facts", []):
        if f.get("state") == "down":
            out[f["l"]] = f"{f['l']}: {f['v']}"
    return out


class Lab:
    def __init__(self, cfg: dict):
        lab = cfg.get("lab") or {}
        self.orbiit = str(lab.get("orbiit", "")).rstrip("/")
        self.pihole = str(lab.get("pihole", "")).rstrip("/")
        # Services left off the Lab page (and out of the alarm): names or
        # patterns like "Swiparr*", case doesn't matter.
        self.hide = [str(h).lower() for h in lab.get("hide") or []]
        self.msg = None
        self._orbiit = None      # httpx client with the session cookie
        self._sid = ""
        self.problems: dict[str, str] = {}   # what is broken right now, for LabAlarm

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

    @staticmethod
    def _stat(item: dict, label: str) -> str:
        for st in item.get("stats") or []:
            if str(st.get("l", "")).upper() == label:
                return str(st.get("v", ""))
        return ""

    @staticmethod
    def _pct(v) -> float:
        try:
            return float(str(v).rstrip("%").strip())
        except ValueError:
            return 0.0

    def _from_orbiit(self, d: dict) -> dict:
        nodes, services, items = [], [], {}
        for g in d.get("groups") or []:
            for it in g.get("items") or []:
                items[it.get("n", "")] = it
                if it.get("nodes"):
                    for n in it["nodes"]:
                        lxc, vm = self._stat(n, "LXC"), self._stat(n, "VM")
                        guests = " · ".join(x for x in (f"LXC {lxc.replace(' ', '')}" if lxc else "",
                                                        f"VM {vm.replace(' ', '')}" if vm and not vm.startswith("0 /") else "") if x)
                        nodes.append({"n": latin(n.get("n", "?"), 15), "state": n.get("state") or "",
                                      "cpu": self._pct(self._stat(n, "CPU")), "mem": self._pct(self._stat(n, "MEM")),
                                      "guests": latin(guests, 23)})
                    continue
                name = str(it.get("n", "?"))
                if any(fnmatch.fnmatchcase(name.lower(), h) for h in self.hide):
                    continue
                services.append({"n": latin(name, 19), "state": it.get("state") or ""})
        bad = [x for x in services + nodes if x["state"] in ("down", "auth", "conf", "rate")]
        warn = [x for x in services if x["state"] == "warn"]
        ok = sum(1 for x in services if x["state"] in ("ok", "idle"))
        # Problems first, so a full list never hides them.
        order = {"down": 0, "auth": 0, "conf": 0, "rate": 0, "warn": 1}
        services.sort(key=lambda x: order.get(x["state"], 2))
        if len(services) > 36:
            services = services[:35] + [{"n": f"+{len(services) - 35} more", "state": ""}]
        summary = f"{len(bad)} broken" if bad else f"{ok} OK" + (f" · {len(warn)} warn" if warn else "")

        facts = []
        pbs = items.get("Proxmox Backup")
        if pbs:
            errs = self._stat(pbs, "ERRORS 24H")
            last = self._stat(pbs, "LAST")
            good = pbs.get("state") == "ok" and errs in ("", "0")
            facts.append({"l": "Backups (PBS)", "v": f"{last} ago" if good else f"{errs} errors" if errs not in ("", "0") else pbs.get("state", "?"),
                          "state": "ok" if good else "down"})
        b2 = items.get("B2 offsite backup")
        if b2:
            facts.append({"l": "Offsite (B2)", "v": f"{self._stat(b2, 'LAST')} ago", "state": b2.get("state") or "ok"})
        scr = items.get("Scrutiny")
        if scr:
            failed = self._stat(scr, "FAILED")
            facts.append({"l": "Disks", "v": f"{self._stat(scr, 'PASSED')} healthy" if failed in ("", "0") else f"{failed} failing",
                          "state": "ok" if failed in ("", "0") else "down"})
        storage = sorted((h for h in (d.get("storage") or {}).get("items") or [] if h.get("aktiivne", True)),
                         key=lambda h: -float(h.get("pct") or 0))[:4]
        return {"type": "lab", "nodes": nodes[:4], "services": services, "summary": summary, "bad": bool(bad),
                "facts": facts, "storage": [{"n": latin(f"{h.get('name')} · {h.get('node')}", 27), "pct": float(h.get("pct") or 0)}
                                            for h in storage]}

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

    def poll(self) -> dict | None:
        try:
            msg = self._from_orbiit(self._orbiit_data()) if self.orbiit else {
                "type": "lab", "nodes": [], "services": [], "summary": "", "bad": False, "facts": [], "storage": []}
        except Exception as e:
            log.info("lab: ORBIIT: %s", e)
            msg = {"type": "lab", "nodes": [], "services": [{"n": "ORBIIT", "state": "down"}],
                   "summary": "ORBIIT unreachable", "bad": True, "facts": [], "storage": []}
        # Pi-hole has its own view on the Stats page (PiHole below).
        self.problems = broken(msg)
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


def _n(v) -> str:
    return f"{int(v or 0):,}"


class PiHole:
    """Stats page, Pi-hole view: the main Pi-hole ([lab] pihole), through Lab's login.

    Client names come from Pi-hole; addresses it can't name can be named in config:

        [lab.names]
        "192.168.1.105" = "vaarikas"
    """
    PAUSE_S = 300

    def __init__(self, lab: Lab, cfg: dict):
        self.lab = lab
        self.enabled = bool(lab.pihole)
        self.names = {str(k): str(v) for k, v in ((cfg.get("lab") or {}).get("names") or {}).items()}
        self.msg: dict | None = None

    def _client(self, c: dict) -> str:
        ip = str(c.get("ip", ""))
        name = self.names.get(ip) or str(c.get("name") or "")
        return latin(name.split(".")[0] if name and not name[0].isdigit() else name or ip, 39)

    def poll(self) -> dict | None:
        get = self.lab._pihole_get
        summary = get("/api/stats/summary")
        q = summary.get("queries") or {}
        block = get("/api/dns/blocking")
        hist = get("/api/history").get("history") or []
        blocked = get("/api/stats/top_domains?blocked=true&count=4").get("domains") or []
        clients = get("/api/stats/top_clients?count=4").get("clients") or []
        # 10-minute buckets; three together make the 48 half hours of a day.
        buckets = []
        for i in range(max(0, len(hist) - 144), len(hist), 3):
            part = hist[i:i + 3]
            buckets.append([sum(int(h.get("total") or 0) for h in part), sum(int(h.get("blocked") or 0) for h in part)])
        cl = summary.get("clients") or {}
        msg = {"type": "pihole", "blocking": str(block.get("blocking") or "unknown"),
               "timer": int(block.get("timer") or 0),
               "stats": [
                   # The four boxes of Pi-hole's own dashboard, in its order.
                   {"l": "Total queries", "v": _n(q.get("total")), "sub": f"{_n(cl.get('active'))} active clients"},
                   {"l": "Queries blocked", "v": _n(q.get("blocked")), "sub": "by the blocklists"},
                   {"l": "Percentage blocked", "v": f"{float(q.get('percent_blocked') or 0):.1f}%", "sub": "of all queries"},
                   {"l": "Domains on lists", "v": _n((summary.get("gravity") or {}).get("domains_being_blocked")),
                    "sub": "being blocked"},
               ],
               "hist": buckets[-48:],
               "blocked": [{"n": latin(d.get("domain", "?"), 39), "c": _n(d.get("count"))} for d in blocked],
               "clients": [{"n": self._client(c), "c": _n(c.get("count"))} for c in clients]}
        if msg == self.msg:
            return None
        self.msg = msg
        return msg

    def command(self, cmd: str):
        """Pause blocking for 5 minutes, or turn it back on."""
        if cmd not in ("pause", "resume"):
            return
        body = {"blocking": cmd == "resume", "timer": None if cmd == "resume" else self.PAUSE_S}
        for _ in range(2):
            self.lab._pihole_get("/api/dns/blocking")   # logs in if needed
            r = httpx.post(f"{self.lab.pihole}/api/dns/blocking", headers={"X-FTL-SID": self.lab._sid},
                           json=body, timeout=8)
            if r.status_code == 401:
                self.lab._sid = ""
                continue
            r.raise_for_status()
            log.info("Pi-hole: blocking %s", "back on" if cmd == "resume" else f"paused for {self.PAUSE_S} s")
            return


class LabAlarm:
    """The red bar along the bottom of the board, only while something is really broken.

    A problem has to last HOLD_S (a blip doesn't count). The bar names the first
    problem and how many more; it goes away by itself once all are fixed. Its id
    changes with the set of problems, so a dismissed bar comes back when it changes.
    """
    HOLD_S = 180

    def __init__(self, lab: Lab, clock=time.monotonic):
        self.lab = lab
        self.enabled = bool(lab.orbiit)
        self._clock = clock
        self._since: dict[str, float] = {}
        self.msg: dict | None = None

    def poll(self) -> dict | None:
        now = self._clock()
        current = dict(self.lab.problems)
        self._since = {k: self._since.get(k, now) for k in current}
        due = [current[k] for k in sorted(current, key=lambda k: self._since[k]) if now - self._since[k] >= self.HOLD_S]
        if due:
            msg = {"type": "lab_alert", "id": hashlib.sha1("|".join(sorted(due)).encode()).hexdigest()[:12],
                   "text": latin(due[0], 63), "more": len(due) - 1}
        else:
            msg = {"type": "lab_alert", "clear": True}
        if msg == self.msg:
            return None
        if due:
            log.info("lab alarm: %s", "; ".join(due))
        elif self.msg and not self.msg.get("clear"):
            log.info("lab alarm cleared")
        self.msg = msg
        return msg
