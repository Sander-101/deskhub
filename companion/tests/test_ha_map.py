"""HA inimese kaart: vaade, joonistus ja kaader plaadile (ilma võrguta)."""
import pathlib
import struct
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from PIL import Image

from deskhub import ha_map

HOME = (59.4015, 24.6795)


class FakeTiles:
    def __init__(self):
        self.asked = []

    def get(self, z, x, y):
        self.asked.append((z, x, y))
        return Image.new("RGB", (256, 256), (40, 40, 40))


def test_view_fits_home_and_person():
    z, cx, cy = ha_map.pick_view((59.4194, 24.8054), HOME)   # 7 km apart
    assert 11 <= z <= 14
    for p in ((59.4194, 24.8054), HOME):
        x, y = ha_map.world_px(*p, z)
        assert abs(x - cx) < ha_map.W / 2 and abs(y - cy) < ha_map.H / 2


def test_view_at_home_is_street_level():
    assert ha_map.pick_view(HOME, HOME)[0] == 15
    assert ha_map.pick_view((52.52, 13.40), HOME)[0] == 15   # far away: the person alone


def test_frame():
    tiles = FakeTiles()
    im = ha_map.render((59.4194, 24.8054), 23, HOME, "#3dd68c", tiles)
    assert im.size == (ha_map.W, ha_map.H) and tiles.asked
    f = ha_map.frame(5, im)
    assert f[:4] == b"HAM1" and struct.unpack("<BBHH", f[4:10]) == (5, 0, ha_map.W, ha_map.H)
    assert len(f) == 10 + ha_map.W * ha_map.H * 2 <= 300 * 1024   # the board's frame limit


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
