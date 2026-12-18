"""HA lamp ja pult, Lab ORBIITi andmetest, GitHubi Status vaade."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import datetime as dt

from deskhub.dev import Dev, ago
from deskhub.lab import HomeAssistant, Lab, chart_detail, games_tile, group_tile, person_detail


def test_light_tile_has_controls():
    ha = HomeAssistant({"homeassistant": {"url": "http://ha", "tiles": [{"entity": "light.l", "label": "Lamp"}]}})
    t = ha._tile_for({"entity": "light.l", "label": "Lamp"}, {
        "state": "on", "attributes": {"brightness": 128, "supported_color_modes": ["color_temp"],
                                      "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500,
                                      "color_temp_kelvin": 2700}})
    assert t["detail"] == "light" and t["bri"] == 50 and t["value"] == "50 %"
    assert (t["kmin"], t["kmax"], t["k"]) == (2200, 6500, 2700)


def test_remote_tile_opens_remote():
    ha = HomeAssistant({})
    t = ha._tile_for({"entity": "media_player.tv", "remote": "remote.tv"}, {"state": "off", "attributes": {}})
    assert t["detail"] == "tv"


def test_remote_key_is_checked():
    ha = HomeAssistant({})
    ha.tiles = [{"entity": "media_player.tv", "remote": "remote.tv"}]
    sent = []
    ha.url = "http://ha"
    import deskhub.lab as lab
    real = lab.httpx.post
    lab.httpx.post = lambda url, **kw: sent.append((url, kw["json"])) or type("R", (), {"raise_for_status": lambda s: None})()
    try:
        ha._headers = lambda: {}
        ha.key(0, "DPAD_UP")
        ha.key(0, "bad key; rm")
    finally:
        lab.httpx.post = real
    assert sent == [("http://ha/api/services/remote/send_command", {"entity_id": "remote.tv", "command": "DPAD_UP"})]


def test_window_group_says_which_is_open():
    conf = {"label": "Aknad", "group": [{"entity": "binary_sensor.k", "label": "Köögiaken"},
                                         {"entity": "binary_sensor.r", "label": "Rõduaken"}]}
    shut = {"state": "off", "attributes": {}}
    t = group_tile(conf, [(conf["group"][0], shut), (conf["group"][1], {"state": "on", "attributes": {}})])
    assert t["detail"] == "list" and t["on"] and t["value"] == "Rõduaken open"
    assert [(r["l"], r["v"], r["on"]) for r in t["rows"]] == [("Köögiaken", "Closed", False), ("Rõduaken", "Open", True)]
    t = group_tile(conf, [(conf["group"][0], shut), (conf["group"][1], None)])
    assert not t["on"] and t["value"] == "All closed" and t["rows"][1]["v"] == "Unavailable"


def test_person_away_shows_distance_and_address():
    t = HomeAssistant({})._tile_for({"entity": "person.b"}, {"state": "not_home", "attributes": {}})
    st = {"state": "not_home", "last_updated": "2026-12-18T10:14:00+00:00",
          "attributes": {"latitude": 59.4194, "longitude": 24.8054}}
    home = {"attributes": {"latitude": 59.4015, "longitude": 24.6795}}
    person_detail(t, st, home, {"state": "Narva mnt 1, Tallinn, Estonia"}, {"state": "88"})
    rows = {r["l"]: r["v"] for r in t["rows"]}
    assert t["value"] == "Away, 7.4 km" and rows["From home"] == "7.4 km"
    assert rows["Address"] == "Narva mnt 1, Tallinn" and rows["Phone battery"] == "88 %"


def test_price_chart_repeats_last_week():
    tz = dt.timezone(dt.timedelta(hours=2))
    now = dt.datetime(2026, 12, 18, 21, 10, tzinfo=tz)
    week = now - dt.timedelta(days=8)
    # Every day: 0.065 at night, 0.093 from 7 to 22.
    points = []
    for d in range(10):
        day = week.replace(hour=0, minute=0) + dt.timedelta(days=d)
        points += [(day, 0.065), (day.replace(hour=7), 0.093), (day.replace(hour=22), 0.065)]
    points = [(t, v) for t, v in points if t <= now]
    t = {}
    chart_detail(t, points, now, "EUR/kWh")
    assert len(t["bars"]) == 48 and t["now"] == 21
    assert t["bars"][3] == 650 and t["bars"][21] == 930 and t["bars"][22] == 650 and t["bars"][24 + 8] == 930
    assert [r["l"] for r in t["rows"]] == ["Now", "From 22:00"]   # cheapest = the next change


def test_games_tile():
    t = games_tile({"games": True, "label": "Mängud"},
                   {"found": True, "playing": None, "recent": [{"appid": 1, "name": "Factorio", "last": 5}]})
    assert t["detail"] == "games" and t["value"] == "Factorio" and not t["on"]
    t = games_tile({"games": True}, {"found": True, "playing": {"appid": 2, "name": "Hades"}, "recent": []})
    assert t["on"] and t["value"] == "Hades"


def test_group_tile_tap_is_ignored():
    ha = HomeAssistant({"homeassistant": {"tiles": [{"label": "Aknad", "group": [{"entity": "binary_sensor.k"}]}]}})
    assert ha.enabled
    ha.tap(0)            # no entity: nothing to toggle, and no KeyError
    ha.set_light(0, {})


def test_lab_from_orbiit():
    d = {"groups": [
        {"items": [{"n": "Nodes", "state": "ok", "nodes": [
            {"n": "Moon", "state": "ok", "stats": [{"l": "VM", "v": "0 / 0"}, {"l": "LXC", "v": "9 / 9"},
                                                   {"l": "CPU", "v": "4%"}, {"l": "MEM", "v": "23%"}]}]}]},
        {"items": [{"n": "Immich", "state": "ok"}, {"n": "Bazarr", "state": "warn"}, {"n": "Sonarr", "state": "auth"},
                   {"n": "Proxmox Backup", "state": "ok", "stats": [{"l": "LAST", "v": "18 h"}, {"l": "ERRORS 24H", "v": "0"}]},
                   {"n": "Scrutiny", "state": "ok", "stats": [{"l": "PASSED", "v": "6"}, {"l": "FAILED", "v": "0"}]}]}],
        "storage": {"items": [{"name": "local", "node": "mars", "pct": 26.7}, {"name": "big", "node": "sun", "pct": 80}]}}
    m = Lab({})._from_orbiit(d)
    assert m["nodes"] == [{"n": "Moon", "state": "ok", "cpu": 4.0, "mem": 23.0, "guests": "LXC 9/9"}]
    assert [s["n"] for s in m["services"]][:2] == ["Sonarr", "Bazarr"]   # vead ees
    assert m["bad"] and m["summary"] == "1 broken"
    assert m["facts"][0] == {"l": "Backups (PBS)", "v": "18 h ago", "state": "ok"}
    assert m["facts"][1]["v"] == "6 healthy"
    assert m["storage"][0]["n"] == "big · sun"
    hidden = Lab({"lab": {"hide": ["immich", "Bazarr*"]}})._from_orbiit(d)
    assert [s["n"] for s in hidden["services"]] == ["Sonarr", "Proxmox Backup", "Scrutiny"]


class FakeResp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeClient:
    def post(self, url, json):
        return FakeResp({"data": {"repository": {"pullRequests": {"nodes": [
            {"number": 7, "title": "Uus asi", "isDraft": False, "updatedAt": "2026-12-17T18:00:00Z", "mergeable": "MERGEABLE",
             "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]}}]}}}})

    def get(self, url, params=None):
        if url.endswith("/runs"):
            return FakeResp({"workflow_runs": [
                {"status": "completed", "conclusion": "failure", "name": "Testid", "display_title": "Katki",
                 "head_branch": "main", "created_at": "2026-12-17T17:30:00Z"},
                {"status": "completed", "conclusion": "success", "name": "Testid", "display_title": "Eile",
                 "head_branch": "main", "created_at": "2026-12-10T10:00:00Z"}]})
        return FakeResp([{}, {}, {}])


def test_dev_message():
    now = dt.datetime(2026, 12, 17, 18, 30, tzinfo=dt.timezone.utc)
    d = Dev({"dev": {"repos": ["me/labor"]}}, get_token=lambda: "x", clock=lambda: now)
    m = d.collect(FakeClient())
    assert m["prs"][0]["state"] == "warn" and m["prs"][0]["m"] == "labor · ready to merge"
    assert m["ci"][0]["state"] == "bad" and m["ci"][0]["age"] == "1h"
    assert m["stats"][1]["v"] == "0/1" and m["stats"][1]["state"] == "bad"
    assert m["stats"][2]["v"] == "3"


def test_ago():
    now = dt.datetime(2026, 12, 17, 12, tzinfo=dt.timezone.utc)
    assert ago("2026-12-17T11:58:00Z", now) == "2m"
    assert ago("2026-12-15T12:00:00Z", now) == "2d"


def test_pihole_message():
    from deskhub.lab import PiHole

    lab = Lab({"lab": {"pihole": "http://ph"}})
    data = {
        "/api/stats/summary": {"queries": {"total": 1000, "blocked": 120, "percent_blocked": 12.0, "unique_domains": 50},
                               "clients": {"active": 3, "total": 5}, "gravity": {"domains_being_blocked": 842681}},
        "/api/dns/blocking": {"blocking": "disabled", "timer": 125.5},
        "/api/history": {"history": [{"total": 10, "blocked": 1}] * 150},
        "/api/stats/top_domains?blocked=true&count=4": {"domains": [{"domain": "ads.example", "count": 99}]},
        "/api/stats/top_clients?count=4": {"clients": [{"name": "", "ip": "192.168.1.105", "count": 7},
                                                       {"name": "lappar.lan", "ip": "192.168.1.127", "count": 5}]},
    }
    lab._pihole_get = lambda path: data[path]
    ph = PiHole(lab, {"lab": {"names": {"192.168.1.105": "vaarikas"}}})
    m = ph.poll()
    assert m["blocking"] == "disabled" and m["timer"] == 125
    assert len(m["hist"]) == 48 and m["hist"][-1] == [30, 3]
    assert m["stats"][3]["v"] == "842,681" and m["stats"][2]["v"] == "12.0%"
    assert [c["n"] for c in m["clients"]] == ["vaarikas", "lappar"]
    assert ph.poll() is None   # unchanged


def test_lab_alarm_waits_and_clears():
    from deskhub.lab import LabAlarm, broken

    msg = {"nodes": [{"n": "Moon", "state": "ok"}],
           "services": [{"n": "Sonarr", "state": "auth"}, {"n": "Bazarr", "state": "warn"}, {"n": "Radarr", "state": "rate"}],
           "facts": [{"l": "Disks", "v": "1 failing", "state": "down"}, {"l": "Offsite (B2)", "v": "18 h ago", "state": "ok"}]}
    assert broken(msg) == {"Sonarr": "Sonarr: Auth failed", "Disks": "Disks: 1 failing"}
    t = [0.0]
    lab = Lab({"lab": {"orbiit": "https://o"}})
    alarm = LabAlarm(lab, clock=lambda: t[0])
    lab.problems = broken(msg)
    assert alarm.poll() == {"type": "lab_alert", "clear": True}   # not yet: a blip
    t[0] = 200
    m = alarm.poll()
    assert m["type"] == "lab_alert" and m["more"] == 1 and m["text"].startswith(("Sonarr", "Disks"))
    assert alarm.poll() is None                                    # unchanged
    lab.problems = {}
    assert alarm.poll() == {"type": "lab_alert", "clear": True}


if __name__ == "__main__":
    import sys
    import traceback

    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception:
                bad += 1
                print("FAIL", name)
                traceback.print_exc()
    print("\nOK" if not bad else f"\nPROBLEMS: {bad}")
    sys.exit(1 if bad else 0)
