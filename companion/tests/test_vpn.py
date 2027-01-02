"""The Stats page's VPN view: the message, the map's areas and markers, its layers."""
import io
import pathlib
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import httpx
from PIL import Image

from deskhub import vpn
from deskhub.lab import Lab

HOME = {"name": "Home", "lat": 48.85, "lon": 2.35}      # Paris


def peer(n, on=False, d=0, u=0, loc=None, hs=None, h24=(0, 0)):
    return {"n": n, "ip": "10.0.0.2", "on": on, "hs": hs, "d": d, "u": u, "h24": list(h24), "loc": loc}


def server(n, peers, state="ok"):
    return {"id": n, "n": n, "state": state, "note": None, "peers": peers,
            "series": {"h24": {"t0": 0, "step": 1800, "d": [0] * 46 + [3000, 600], "u": [0] * 46 + [1000, 0]}}}


def data():
    now = time.time()
    return {"vpn": {"name": "VPN", "home": HOME, "servers": [
        server("Main", [peer("Phone", True, 12_400_000, 800_000, {"home": False, "city": "Lyon", "cc": "FR", "net": "Telco",
                                                                "lat": 45.76, "lon": 4.84}, now, (5 * 2**30, 2**30)),
                        peer("Tablet", hs=now - 7200), peer("Old", hs=None)]),
        server("Friend", [peer("Laptop", True, 2000, 500, {"home": True, "city": "Home network", "lat": 48.85, "lon": 2.35}, now)])]}}


def jpeg(size=(400, 300)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (40, 90, 60)).save(out, "JPEG")
    return out.getvalue()


def make(d, get=None, cfg=None, now=None):
    lab = Lab({"lab": {"orbiit": "https://orbiit"}})
    lab.data, lab.data_at = d, 0.0
    lab.asked = []

    def orbiit_get(path):
        lab.asked.append(path)
        if get is None:
            raise httpx.ConnectError("no network in tests")
        return httpx.Response(200, content=get(path))

    lab.orbiit_get = orbiit_get
    now = now or [0.0]
    return vpn.Vpn(lab, cfg or {}, clock=lambda: now[0], folder=pathlib.Path(tempfile.mkdtemp()) / "vpn-map"), lab


def test_message():
    v, _ = make(data())
    m = v.poll()
    assert [s["v"] for s in m["stats"]] == ["2 / 4", "12.4 Mb/s", "800 kb/s", "6.0 GB"], m["stats"]
    assert (m["down"], m["up"], m["view"], m["note"]) == ("5.0 GB", "1.0 GB", "Auto", "")
    assert len(m["hist"]) == 48 and m["hist"][46] == [750, 250] and m["hist"][47] == [150, 0]
    assert [(p["n"], p["s"], p["a"], p["st"]) for p in m["peers"]] == [
        ("Phone", "Lyon, FR · Telco", "12.4 Mb/s", "on"), ("Laptop", "Home network", "2 kb/s", "on"),
        ("Tablet", "Main", "2 h ago", ""), ("Old", "Main", "never", "")]
    assert v.poll() is None   # unchanged


def test_fields_fit_the_board():
    d = data()
    d["vpn"]["servers"][0]["peers"] = [
        peer("Õ" * 60, True, 9.9e9, 9.9e9, {"home": False, "city": "Ü" * 60, "lat": 45, "lon": 4}, 1, (9e15, 9e15))] * 20
    v, _ = make(d)
    m = v.poll()
    assert len(m["peers"]) == 12 and m["peers"][-1]["n"] == "+10 more", m["peers"][-1]
    for p in m["peers"]:
        assert len(p["n"].encode()) < 28 and len(p["s"].encode()) < 40 and len(p["a"]) < 16 and len(p["b"]) < 16, p
    assert all(len(s["l"]) < 16 and len(s["v"]) < 16 for s in m["stats"])
    assert len(m["down"]) < 12 and all(0 <= x <= 1000 for h in m["hist"] for x in h)


def test_broken_and_missing():
    d = data()
    d["vpn"]["servers"][1] = {"id": "f", "n": "Friend", "state": "auth", "note": "x", "peers": [], "series": None}
    v, _ = make(d)
    m = v.poll()
    assert m["peers"][0] == {"n": "Friend", "s": "Auth failed", "a": "", "b": "", "st": "bad"}
    assert m["hist"][46] == [750, 250]
    # An ORBIIT without the VPN, or none read yet: the board never shows the view.
    for none in (None, {}, {"vpn": None}):
        assert make(none)[0].poll() is None
    # No servers and no home: still a message and a picture.
    v, _ = make({"vpn": {"servers": []}})
    assert v.poll()["stats"][0]["v"] == "0 / 0" and len(v.take_frames()) == 1


def test_stale():
    now = [0.0]
    v, lab = make(data(), now=now)
    v.poll()
    now[0] = 200.0
    assert v.poll() == {"type": "vpn", "note": "ORBIIT doesn't answer"}
    lab.data_at = 190.0
    assert v.poll()["note"] == ""


def test_frame_only_when_the_map_changes():
    d = data()
    v, _ = make(d)
    v.poll()
    (f,) = v.take_frames()
    assert f[:4] == b"VPM1" and struct.unpack("<HH", f[4:8]) == (440, 196) and len(f) == 8 + 440 * 196 * 2
    assert len(f) < 300 * 1024      # MAX_FRAME on the board
    d["vpn"]["servers"][0]["peers"][0]["d"] += 1_000_000
    assert v.poll() and v.take_frames() == []          # new numbers, same map
    d["vpn"]["servers"][0]["peers"][0]["loc"]["lat"] = 43.3
    v.poll()
    assert len(v.take_frames()) == 1 and v.all_frames()
    dock, _ = make(d, cfg={"pages": {"nav": "bottom"}})
    dock.poll()
    assert struct.unpack("<HH", dock.take_frames()[0][4:8]) == (528, 144)


def test_tap_goes_through_the_areas():
    v, _ = make(data())
    seen = []
    for _ in range(6):
        seen.append(v.poll()["view"])
        assert len(v.take_frames()) == 1
        v.command("map")
    assert seen == ["Auto", "City", "Region", "Europe", "World", "Auto"]
    v.command("nonsense")
    assert v.view == 1


def test_target():
    home, lyon, york = vpn.merc(48.85, 2.35), vpn.merc(45.76, 4.84), vpn.merc(40.7, -74.0)
    for points in ([], [lyon], [york, lyon]):
        x, y, mpp = vpn.target(0, home, points, 440, 196)
        for p in [home] + points:
            assert abs(p[0] - x) / mpp < 205 and abs(p[1] - y) / mpp < 90, (points, p)
    x, y, mpp = vpn.target(4, home, [], 440, 196)
    assert abs(mpp * 440 - 2 * vpn.MERC) < 1 and abs(x) < 1    # the whole world, once
    x, y, mpp = vpn.target(1, home, [york], 440, 196)
    assert (x, y) == home and mpp < 400


def test_layers():
    every = lambda i: True
    city = vpn.merc(59.4, 24.7)
    assert vpn.needed(*city, 196, 440, 196, every) == [3]      # the finest covers it: nothing else is read
    assert vpn.needed(*city, 4300, 440, 196, every) == [2]
    assert vpn.needed(*city, 196, 440, 196, lambda i: i < 2) == [1]
    assert vpn.needed(*vpn.merc(0, 100), 196, 440, 196, every) == [0]
    assert vpn.needed(0, 2_000_000, 2 * vpn.MERC / 440, 440, 196, every) == [0]


def test_markers():
    at = lambda p: p
    dev = lambda n, p, home=False: {"n": n, "p": p, "home": home, "busy": False}
    g = vpn.group((100, 100), [dev("a", (300, 300), True), dev("b", (105, 100)), dev("c", (200, 100)), dev("d", (210, 105))], at)
    assert [(m["names"], m["home"]) for m in g] == [(["a", "b"], True), (["c", "d"], False)]
    assert g[1]["p"] == (200, 100)


def test_label_font():
    font, plain = vpn.label_font(26)
    assert plain("Sülearvuti") == "Sülearvuti" and font.getname()[0].startswith("Inter")
    inter, vpn.INTER = vpn.INTER, pathlib.Path("missing.ttf")
    try:
        assert vpn.label_font(26)[1]("Sülearvuti · A") == "Sulearvuti - A"
        v, _ = make(data())          # installed without the repo: still a map
        v.poll()
        assert len(v.take_frames()) == 1
    finally:
        vpn.INTER = inter


def test_layers_from_orbiit():
    now = [0.0]
    v, lab = make(data(), get=lambda path: jpeg(), now=now)
    v.poll()
    assert lab.asked and all(a.startswith("/kaart/") and a.endswith(".jpg") for a in lab.asked)
    n = len(lab.asked)
    v._key = None
    v.poll()
    assert len(lab.asked) == n                          # from disk
    # Something else than a picture: not kept, and asked again only later.
    v, lab = make(data(), get=lambda path: b"<html>login</html>", now=now)
    v.poll()
    assert not list(v.folder.glob("*.jpg")) and len(v.take_frames()) == 1
    n = len(lab.asked)
    v.poll()
    assert len(lab.asked) == n
    lab.orbiit_get = lambda path: httpx.Response(200, content=jpeg())
    now[0] = lab.data_at = 700.0
    v.poll()
    assert list(v.folder.glob("*.jpg")) and len(v.take_frames()) == 1    # the map got its picture


def test_lab_keeps_the_data():
    lab = Lab({"lab": {"orbiit": "https://orbiit"}})
    lab._orbiit = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"vpn": {"servers": []}})))
    lab.poll()
    assert lab.data == {"vpn": {"servers": []}} and time.monotonic() - lab.data_at < 5


def test_texts():
    assert [vpn.rate(x) for x in (0, 999, 1000, 1_250_000, 250_000_000)] == ["0 kb/s", "0 kb/s", "1 kb/s", "1.2 Mb/s", "250 Mb/s"]
    assert [vpn.size(x) for x in (0, 999, 2048, 5 * 2**30)] == ["0 B", "999 B", "2.0 KB", "5.0 GB"]
    assert [vpn.ago(1000 - s, 1000) for s in (30, 300)] == ["0 min ago", "5 min ago"] and vpn.ago(0, 5) == "never"


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:
                import traceback
                traceback.print_exc()
                failed += 1
                print("FAIL", name, repr(e))
    print("\nOK" if not failed else f"\n{failed} FAILED")
    sys.exit(1 if failed else 0)
