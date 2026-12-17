"""deskhub-backup: the encrypted setup file, shortcut swaps, board settings.

    uv run python tests/test_backup.py
"""
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import tomlkit

from deskhub import backup_cli as b

problems = []


def check(ok, what):
    if not ok:
        problems.append(what)


class FakeKeyring:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get_password(self, s, u):
        return self.data.get((s, u))

    def set_password(self, s, u, v):
        self.data[(s, u)] = v


# The file: round trip, wrong passphrase.
blob = b.seal({"a": 1}, "correct horse battery")
check(b.unseal(blob, "correct horse battery") == {"a": 1}, "round trip")
try:
    b.unseal(blob, "wrong passphrase!")
    problems.append("wrong passphrase accepted")
except ValueError:
    pass
check(b"correct" not in blob and b'"a"' not in blob, "contents are encrypted")

# Shortcuts: Linux -> Windows swaps the missing programs only.
doc = tomlkit.parse('''
[[shortcuts]]
label = "Terminal"
action = "run"
target = "ghostty"
[[shortcuts]]
label = "Screenshot"
action = "run"
target = "spectacle --region"
[[shortcuts]]
label = "Notes"
action = "run"
target = "notepad"
''')
changed = b.adapt_shortcuts(doc, windows=True, which=lambda p: p in ("wt", "notepad"))
tiles = doc["shortcuts"]
check(tiles[0]["target"] == "wt" and tiles[1]["action"] == "keys" and tiles[1]["target"] == "win+shift+s",
      f"windows swaps {changed}")
check(tiles[2]["target"] == "notepad", "a program that exists stays")
back = b.adapt_shortcuts(doc, windows=False, which=lambda p: p in ("ghostty", "spectacle"))
check(tiles[0]["target"] == "ghostty" and tiles[1]["target"] == "spectacle --region", f"and back {back}")

# Export then import on a "new PC".
with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    old, new = d / "old", d / "new"
    for p in (old / "companion", old / "firmware", new / "companion", new / "firmware"):
        p.mkdir(parents=True)
    (old / "companion" / "config.toml").write_text(
        '[hub]\ntoken = "abc"\n[[media.servers]]\ntype = "jellyfin"\nurl = "http://J:8096"\n'
        '[[shortcuts]]\nlabel = "Terminal"\naction = "run"\ntarget = "ghostty"\n', encoding="utf-8")
    (old / "firmware" / "sdkconfig").write_text(
        'CONFIG_OTHER=y\nCONFIG_HUB_TOKEN="abc"\nCONFIG_HUB_WIFI_SSID="Net"\n# CONFIG_HUB_FAHRENHEIT is not set\n',
        encoding="utf-8")
    (new / "firmware" / "sdkconfig.defaults").write_text('CONFIG_HUB_TOKEN="change-me"\nCONFIG_X=1\n', encoding="utf-8")
    old_kr = FakeKeyring({("deskhub-pihole", "password"): "pw", ("deskhub-media", "http://j:8096"): "key",
                          ("deskhub-other", "x"): "not ours"})
    b._keyring = lambda: old_kr
    out = d / "x.dhub"
    payload = b.export(old / "companion" / "config.toml", old / "firmware", out, "passphrase-123")
    check({(s["service"], s["user"]) for s in payload["secrets"]} ==
          {("deskhub-pihole", "password"), ("deskhub-media", "http://j:8096")}, f"secrets {payload['secrets']}")
    new_kr = FakeKeyring()
    b._keyring = lambda: new_kr
    (new / "companion" / "config.toml").write_text("[hub]\n", encoding="utf-8")
    _, changed = b.do_import(out.read_bytes(), "passphrase-123", new / "companion" / "config.toml",
                             new / "firmware", windows=True, which=lambda p: p == "wt")
    cfg = tomlkit.parse((new / "companion" / "config.toml").read_text(encoding="utf-8"))
    check(cfg["hub"]["token"] == "abc", "token kept")
    check(cfg["shortcuts"][0]["target"] == "wt", "terminal swapped")
    check(list((new / "companion").glob("config.toml.enne-importi-*")), "old config backed up")
    sdk = (new / "firmware" / "sdkconfig").read_text(encoding="utf-8")
    check('CONFIG_HUB_TOKEN="abc"' in sdk and 'CONFIG_HUB_WIFI_SSID="Net"' in sdk and "CONFIG_X=1" in sdk, sdk)
    check(new_kr.data == {("deskhub-pihole", "password"): "pw", ("deskhub-media", "http://j:8096"): "key"},
          f"keyring {new_kr.data}")

print("\nPROBLEMS:" if problems else "\nOK", problems if problems else "")
sys.exit(1 if problems else 0)
