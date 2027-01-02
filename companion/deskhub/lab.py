"""The lab pages: Home Assistant tiles, the lab's health (ORBIIT + Pi-hole) and the
living-room LED panel mirror. Passwords come from the keyring (deskhub-secrets).

config.toml:

    [homeassistant]
    url = "http://192.168.1.90"
    [[homeassistant.tiles]]
    entity = "light.kontori_lamp"
    label = "Office lamp"            # optional, else HA's name
    icon = "lightbulb"               # optional, else by the entity's kind
    [[homeassistant.tiles]]          # several sensors in one tile; a tap lists them
    label = "Windows"
    group = [{ entity = "binary_sensor.kitchen_window", label = "Kitchen" }]
    [[homeassistant.tiles]]          # power now; a tap: each plug now, today, this month
    label = "Power"
    power = [{ label = "PC", power = "sensor.pc_power", energy = "sensor.pc_energy",
               cost = "sensor.pc_cost" }]
    [[homeassistant.tiles]]          # Team Tracker matches: live, next, latest results
    label = "Football"
    football = "sensor.football_*"

    [lab]
    orbiit = "https://orbiit.home"
    pihole = "http://192.168.1.10"

    [mirror]
    url = "http://192.168.1.105:8090/kaader"
"""
import datetime as dt
import fnmatch
import hashlib
import json
import logging
import math
import ssl
import struct
import time

import httpx

from .secrets_cli import get as secret
from .text import ascii_fold

log = logging.getLogger(__name__)

GOOD, BAD, WARN, ACCENT, INFO = "#3dd68c", "#ff6b6b", "#ffb224", "#ffb224", "#5b9bf0"
SPORT = "#a78bfa"
STATS_EVERY = 300      # seconds between Home Assistant statistics reads (today, this month)
STATES_EVERY = 60      # seconds between reads of all states (to find a pattern's sensors)


def latin(s: str, limit: int) -> str:
    """Keep what the board's Latin-1 font can draw (ä, õ, ö, ü...), fold the rest.
    The limit is in bytes: the board's fields are 24 bytes of UTF-8."""
    out = "".join(c if ord(c) < 0x100 or c == "€" else ascii_fold(c) for c in str(s))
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
        self.tiles = [t for t in ha.get("tiles") or []
                      if isinstance(t, dict) and (t.get("entity") or t.get("group") or t.get("power")
                                                  or t.get("football"))][:12]
        self.msg = None
        self._stats = {}         # statistic id -> {"day": change, "month": change}
        self._stats_at = 0.0
        self._all = []           # every state, for football's pattern
        self._all_at = 0.0
        self.maps = {}           # tile index -> (where, HAM1 frame)
        self.new_maps = []       # frames not sent yet
        self._tiles_src = None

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
        now = dt.datetime.now().astimezone()
        with httpx.Client(timeout=8, headers=headers) as c:
            states = {}

            def get(entity: str) -> dict | None:
                if entity not in states:
                    r = c.get(f"{self.url}/api/states/{entity}")
                    states[entity] = r.json() if r.status_code == 200 else None
                return states[entity]

            for i, conf in enumerate(self.tiles):
                if conf.get("group"):
                    items = [g for g in conf["group"] if isinstance(g, dict) and g.get("entity")]
                    tiles.append(group_tile(conf, [(g, get(g["entity"])) for g in items]))
                    continue
                if conf.get("power"):
                    plugs = [p for p in conf["power"] if isinstance(p, dict) and p.get("power")]
                    tiles.append(power_tile(conf, [(p, get(p["power"])) for p in plugs], self._statistics(plugs)))
                    continue
                if conf.get("football"):
                    tiles.append(football_tile(conf, self._matching(c, str(conf["football"])), now))
                    continue
                st = get(conf["entity"])
                tile = self._tile_for(conf, st)
                domain = conf["entity"].split(".")[0]
                if domain == "person" and st:
                    tracker = (st.get("attributes") or {}).get("source", "")
                    phone = tracker.split(".", 1)[1] if tracker.startswith("device_tracker.") else ""
                    home = get("zone.home")
                    person_detail(tile, st, home,
                                  get(f"sensor.{phone}_geocoded_location") if phone else None,
                                  get(f"sensor.{phone}_battery_level") if phone else None)
                    if conf.get("map", True) and self._map(i, st, home, tile["color"]):
                        tile["map"] = True
                tiles.append(tile)
        msg = {"type": "panel", "page": "ha", "tiles": tiles}
        if msg == self.msg:
            return None
        self.msg = msg
        return msg

    def _matching(self, c: httpx.Client, pattern: str) -> list[dict]:
        """States whose entity id matches a pattern ("sensor.jalgpall_*"), read once a minute."""
        if time.time() - self._all_at > STATES_EVERY:
            r = c.get(f"{self.url}/api/states")
            r.raise_for_status()
            self._all, self._all_at = r.json(), time.time()
        return [st for st in self._all if fnmatch.fnmatch(st.get("entity_id", ""), pattern)]

    def _statistics(self, plugs: list[dict]) -> dict:
        """Today's and this month's change of each plug's energy and cost, as Home
        Assistant's statistic cards count them. Over the WebSocket API (REST has no
        statistics), every few minutes."""
        ids = [p[k] for p in plugs for k in ("energy", "cost") if p.get(k)]
        if not ids or (time.time() - self._stats_at < STATS_EVERY and all(x in self._stats for x in ids)):
            return self._stats
        from websockets.sync.client import connect

        token = self._headers()["Authorization"].split(" ", 1)[1]
        url = "ws" + self.url[4:] + "/api/websocket"
        try:
            with connect(url, open_timeout=8, close_timeout=2) as ws:
                ws.recv(timeout=8)                                     # auth_required
                ws.send(json.dumps({"type": "auth", "access_token": token}))
                if json.loads(ws.recv(timeout=8)).get("type") != "auth_ok":
                    raise RuntimeError("Home Assistant refused the token")
                n = 0
                for sid in ids:
                    for period in ("day", "month"):
                        n += 1
                        ws.send(json.dumps({"id": n, "type": "recorder/statistic_during_period",
                                            "statistic_id": sid, "calendar": {"period": period},
                                            "types": ["change"]}))
                        r = json.loads(ws.recv(timeout=8))
                        change = (r.get("result") or {}).get("change")
                        if change is not None:
                            self._stats.setdefault(sid, {})[period] = change
            self._stats_at = time.time()
        except Exception as e:
            log.warning("home assistant statistics: %s", e)
            self._stats_at = time.time() - STATS_EVERY + 60   # try again in a minute
        return self._stats

    def _map(self, i: int, st: dict, home: dict | None, color: str) -> bool:
        """Draw the person's map when they moved (about 20 m) or none was drawn yet.
        True when there is a map for the tile."""
        a = st.get("attributes") or {}
        try:
            lat, lon = float(a["latitude"]), float(a["longitude"])
        except (KeyError, TypeError, ValueError):
            return False
        ha = (home or {}).get("attributes") or {}
        try:
            home_at = (float(ha["latitude"]), float(ha["longitude"]))
        except (KeyError, TypeError, ValueError):
            home_at = None
        where = (round(lat, 4), round(lon, 4), round(float(a.get("gps_accuracy") or 0), -1), home_at, color)
        if i in self.maps and self.maps[i][0] == where:
            return True
        from . import ha_map

        if self._tiles_src is None:
            self._tiles_src = ha_map.TileSource()
        try:
            im = ha_map.render((lat, lon), float(a.get("gps_accuracy") or 0), home_at, color, self._tiles_src)
        except Exception as e:
            log.warning("home assistant map: %s", e)
            return i in self.maps
        frame = ha_map.frame(i, im)
        self.maps[i] = (where, frame)
        self.new_maps.append(frame)
        return True

    def take_frames(self) -> list[bytes]:
        """Maps drawn since the last call, to send to the board."""
        out, self.new_maps = self.new_maps, []
        return out

    def all_frames(self) -> list[bytes]:
        """Every map, for a board that just (re)connected."""
        return [f for _, f in self.maps.values()]

    def set_light(self, i: int, values: dict):
        """From the light dialog: brightness_pct or color_temp_kelvin."""
        if not 0 <= i < len(self.tiles) or not self.tiles[i].get("entity"):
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
        if not 0 <= i < len(self.tiles) or not self.tiles[i].get("entity"):
            return
        entity = self.tiles[i]["entity"]
        domain = entity.split(".")[0]
        if domain not in TOGGLE_DOMAINS:
            return
        log.info("home assistant: toggle %s", entity)
        httpx.post(f"{self.url}/api/services/{domain}/toggle", headers=self._headers(),
                   json={"entity_id": entity}, timeout=8).raise_for_status()


def group_tile(conf: dict, items: list) -> dict:
    """Several door or window sensors in one tile: lit when any is open, a tap lists them."""
    rows, opened = [], []
    for g, st in items:
        label = g.get("label") or ((st or {}).get("attributes") or {}).get("friendly_name") or g["entity"]
        state = (st or {}).get("state", "unavailable")
        if state in ("unavailable", "unknown"):
            value = "Unavailable"
        else:
            value = "Open" if state == "on" else "Closed"
        if state == "on":
            opened.append(label)
        rows.append({"l": latin(label, 23), "v": value, "on": state == "on"})
    if not opened:
        value = "All closed" if rows else "Nothing set"
    elif len(opened) == 1:
        value = f"{opened[0]} open"
    else:
        value = f"{len(opened)} open"
    tile = _tile(conf.get("label") or "Windows", value, conf.get("icon") or "window", on=bool(opened), color=WARN)
    tile.update(detail="list", rows=rows[:6])
    return tile


def distance_km(a: dict, b: dict) -> float | None:
    """Great-circle distance between two states' latitude/longitude, in km."""
    try:
        la1, lo1, la2, lo2 = (math.radians(float(x)) for x in
                              (a["latitude"], a["longitude"], b["latitude"], b["longitude"]))
    except (KeyError, TypeError, ValueError):
        return None
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def _km(d: float) -> str:
    return f"{d * 1000:.0f} m" if d < 1 else f"{d:.1f} km" if d < 10 else f"{d:.0f} km"


def person_detail(tile: dict, st: dict, home: dict | None, geo: dict | None, battery: dict | None):
    """A person tile opens where they are: the phone's address, how far from home, when
    the phone last reported and its battery. The address needs the HA app's Geocoded
    location sensor on that phone; without it there is only the distance."""
    attrs = st.get("attributes") or {}
    state = st.get("state", "")
    rows = []
    place = (geo or {}).get("state", "")
    if place and place not in ("unavailable", "unknown"):
        parts = place.split(", ")
        if len(parts) >= 3:
            place = ", ".join(parts[:-1])   # "..., Tallinn, Estonia": the country doesn't fit
        rows.append({"l": "Address", "v": latin(place, 39)})
    elif state not in ("home", "not_home", "unknown", "unavailable", ""):
        rows.append({"l": "Zone", "v": latin(state.replace("_", " ").title(), 39)})
    d = distance_km(attrs, (home or {}).get("attributes") or {})
    if d is not None and state != "home":
        rows.append({"l": "From home", "v": _km(d)})
        if state == "not_home":
            tile["value"] = latin(f"Away, {_km(d)}", 23)
    # The phone in one row: when it last told where it is, and its battery.
    phone = []
    when = st.get("last_updated") or st.get("last_changed")
    if when:
        try:
            t = dt.datetime.fromisoformat(when).astimezone()
            today = t.date() == dt.datetime.now().astimezone().date()
            phone.append("seen " + t.strftime("%H:%M" if today else "%d.%m %H:%M"))
        except ValueError:
            pass
    level = (battery or {}).get("state", "")
    if level and level not in ("unavailable", "unknown"):
        phone.append(f"battery {level} %")
    if phone:
        rows.append({"l": "Phone", "v": ", ".join(phone)})
    if rows:
        tile.update(detail="list", rows=rows)


def _kwh(v: float) -> str:
    return f"{v:.2f} kWh" if v < 100 else f"{v:.0f} kWh"


def power_tile(conf: dict, plugs: list, stats: dict) -> dict:
    """Power now, summed over the plugs; a tap opens a table: each plug's watts now,
    and its kWh (and cost, where there is a cost sensor) today and this month."""
    rows, total_w = [], 0.0
    sums = {"day": [0.0, 0.0], "month": [0.0, 0.0]}   # kWh, €
    any_cost = False
    for p, st in plugs:
        try:
            w = float((st or {}).get("state"))
            total_w += w
            now = f"{w:.0f} W"
        except (TypeError, ValueError):
            now = "-"
        cells = [now]
        for period in ("day", "month"):
            kwh = (stats.get(p.get("energy"), {}) or {}).get(period)
            eur = (stats.get(p.get("cost"), {}) or {}).get(period) if p.get("cost") else None
            if kwh is None:
                cells.append("-")
                continue
            sums[period][0] += kwh
            if eur is not None:
                any_cost = True
                sums[period][1] += eur
            cells.append(_kwh(kwh) + (f"\n{eur:.2f} €" if eur is not None else ""))
        rows.append({"l": latin(p.get("label") or p["power"], 23), "v": latin("\t".join(cells), 63)})
    if len(rows) > 1:
        cells = [f"{total_w:.0f} W"] + [_kwh(k) + (f"\n{e:.2f} €" if any_cost else "") for k, e in sums.values()]
        rows.append({"l": "Total", "v": latin("\t".join(cells), 63), "on": True})
    tile = _tile(conf.get("label") or "Power", f"{total_w:.0f} W", conf.get("icon") or "electric_bolt",
                 on=False, color=INFO)
    tile.update(detail="list", cols="NOW\tTODAY\tTHIS MONTH", rows=rows[:6])
    return tile


def _match(st: dict) -> dict:
    a = st.get("attributes") or {}
    home = a.get("team_homeaway") == "home"
    team, opp = a.get("team_name") or a.get("team_abbr") or "?", a.get("opponent_name") or a.get("opponent_abbr") or "?"
    ts, os_ = a.get("team_score"), a.get("opponent_score")
    try:
        when = dt.datetime.fromisoformat(str(a.get("date")).replace("Z", "+00:00")).astimezone()
    except ValueError:
        when = None
    return {"state": st.get("state", ""), "when": when, "clock": str(a.get("clock") or ""),
            "home": team if home else opp, "away": opp if home else team,
            "hs": ts if home else os_, "as": os_ if home else ts, "league": a.get("league") or ""}


def _day(when: dt.datetime, now: dt.datetime) -> str:
    d = (when.date() - now.date()).days
    if d == 0:
        return "Today"
    if d == 1:
        return "Tomorrow"
    if d == -1:
        return "Yesterday"
    return when.strftime("%a %d.%m")


def football_tile(conf: dict, states: list[dict], now: dt.datetime) -> dict:
    """Team Tracker sensors in one tile: the live match with its score, else the next
    one. A tap lists live matches, then the coming ones, then the latest results.
    A match that several teams' sensors share shows once."""
    seen, live, coming, done = set(), [], [], []
    for st in states:
        m = _match(st)
        if m["state"] not in ("PRE", "IN", "POST") or not m["when"]:
            continue
        key = (m["when"], frozenset((m["home"], m["away"])))
        if key in seen:
            continue
        seen.add(key)
        {"IN": live, "PRE": coming, "POST": done}[m["state"]].append(m)
    coming.sort(key=lambda m: m["when"])
    done.sort(key=lambda m: m["when"], reverse=True)

    def score(m):
        return f"{m['home']} {m['hs'] or 0}-{m['as'] or 0} {m['away']}"

    rows = [{"l": latin(f"Live {m['clock']}", 23), "v": latin(score(m), 63), "on": True} for m in live]
    rows += [{"l": latin(f"{_day(m['when'], now)} {m['when']:%H:%M}", 23),
              "v": latin(f"{m['home']} - {m['away']}", 63)} for m in coming[:max(2, 6 - len(rows) - min(2, len(done)))]]
    rows += [{"l": latin(f"{_day(m['when'], now)}, FT", 23), "v": latin(score(m), 63)} for m in done]
    rows = rows[:6]
    if live:
        m = live[0]
        value = f"{m['home'][:9]} {m['hs'] or 0}-{m['as'] or 0} {m['away'][:9]}"
    elif coming:
        m = coming[0]
        value = f"{_day(m['when'], now)} {m['when']:%H:%M}" if m["when"].date() <= now.date() + dt.timedelta(days=1) \
            else f"Next {m['when']:%d.%m}"
    else:
        value = "No matches"
    tile = _tile(conf.get("label") or "Football", value, conf.get("icon") or "sports_soccer", on=bool(live), color=SPORT)
    if rows:
        tile.update(detail="list", rows=rows)
    return tile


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
        self.data: dict | None = None   # ORBIIT's last data.json and when it came, for the VPN view
        self.data_at = 0.0
        self._sid = ""
        self.problems: dict[str, str] = {}   # what is broken right now, for LabAlarm

    @property
    def enabled(self) -> bool:
        return bool(self.orbiit or self.pihole)

    def orbiit_get(self, path: str) -> httpx.Response:
        """A file from ORBIIT, logging in when the session is gone."""
        if self._orbiit is None:
            # orbiit.home's certificate comes from the lab's own CA, which the
            # system trusts (httpx's bundled list doesn't know it).
            self._orbiit = httpx.Client(verify=ssl.create_default_context(), timeout=10)
        r = self._orbiit.get(f"{self.orbiit}{path}")
        if r.status_code == 401:
            user, pw = secret("orbiit", "username"), secret("orbiit", "password")
            if not pw:
                raise RuntimeError("no ORBIIT login: uv run deskhub-secrets set orbiit")
            self._orbiit.post(f"{self.orbiit}/login", data={"username": user, "password": pw, "next": "/"})
            r = self._orbiit.get(f"{self.orbiit}{path}")
        r.raise_for_status()
        return r

    def _orbiit_data(self) -> dict:
        d = self.orbiit_get("/data.json").json()
        self.data, self.data_at = d, time.monotonic()
        return d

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
