"""Move a working Desk Hub setup to another PC (or the other OS of a dual boot).

    uv run deskhub-backup export [file]   # config, board settings and stored secrets
    uv run deskhub-backup import <file>   # on the new PC: everything back in place

One file holds config.toml, the board's settings from firmware/sdkconfig (Wi-Fi,
the shared token, city...) and the passwords and tokens the companion keeps in the
system keyring. The file is encrypted with a passphrase you choose (scrypt +
AES-GCM), so it can sit on a USB stick next to a password database.

Import keeps the board's token: the companion on the new PC talks to the board as it
is, nothing is flashed. Shortcuts that run a program the new PC doesn't have are
swapped for its counterpart (Linux <-> Windows), the rest stay as they were.
"""
import argparse
import datetime as dt
import getpass
import json
import os
import pathlib
import platform
import shutil
import sys

import tomlkit

MAGIC = b"DHUB1\n"
DEFAULT_NAME = "deskhub-seadistus.dhub"
MIN_PASS = 10

# Shortcut programs per OS. Each pair: (Linux tile, Windows tile); import keeps a
# tile whose program exists and otherwise swaps it for the other side's.
SWAPS = [
    ({"action": "run", "target": "ghostty"}, {"action": "run", "target": "wt"}),
    ({"action": "run", "target": "konsole"}, {"action": "run", "target": "wt"}),
    ({"action": "run", "target": "spectacle --region"}, {"action": "keys", "target": "win+shift+s"}),
]


# ---- what goes in --------------------------------------------------------------

def _keyring():
    import keyring

    return keyring


def secret_slots(cfg: dict) -> list[tuple[str, str]]:
    """Every (service, user) the companion may have in the keyring for this config."""
    from .secrets_cli import SECRETS, _service

    slots = [(_service(name), f.rstrip("!")) for name, (_, fields) in SECRETS.items() for f in fields]
    slots += [("deskhub-github", "token"), ("deskhub-steam", "web_api_key"), ("deskhub-media", "client-id")]
    media = cfg.get("media") or {}
    for s in list(media.get("servers") or []) + list(cfg.get("media_servers") or []):
        if isinstance(s, dict) and s.get("url"):
            slots.append(("deskhub-media", str(s["url"]).rstrip("/").lower()))
    cal = cfg.get("calendar") or {}
    for c in list(cal.get("caldav") or []) + list(cal.get("accounts") or []):
        if isinstance(c, dict) and c.get("username"):
            slots.append(("deskhub-caldav", str(c["username"])))
    seen, out = set(), []
    for s in slots:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def firmware_settings(sdkconfig: pathlib.Path) -> dict[str, str]:
    """The board's own settings: every CONFIG_HUB_ line, value as written."""
    out = {}
    if sdkconfig.is_file():
        for line in sdkconfig.read_text(encoding="utf-8").splitlines():
            if line.startswith("CONFIG_HUB_") and "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
    return out


# ---- the file ------------------------------------------------------------------

def _key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode("utf-8"))


def seal(payload: dict, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    body = AESGCM(_key(passphrase, salt)).encrypt(nonce, json.dumps(payload).encode("utf-8"), MAGIC)
    return MAGIC + salt + nonce + body


def unseal(blob: bytes, passphrase: str) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not blob.startswith(MAGIC):
        raise ValueError("not a Desk Hub backup file")
    rest = blob[len(MAGIC):]
    salt, nonce, body = rest[:16], rest[16:28], rest[28:]
    try:
        return json.loads(AESGCM(_key(passphrase, salt)).decrypt(nonce, body, MAGIC))
    except InvalidTag:
        raise ValueError("wrong passphrase (or the file is damaged)") from None


# ---- import helpers ------------------------------------------------------------

def _program(target: str) -> str:
    import shlex

    try:
        return shlex.split(target)[0]
    except (ValueError, IndexError):
        return ""


def adapt_shortcuts(doc, windows: bool, which=shutil.which) -> list[str]:
    """Swap shortcuts whose program isn't here for this OS's counterpart. Returns what changed."""
    changed = []
    for tile in doc.get("shortcuts") or []:
        action, target = tile.get("action"), str(tile.get("target", ""))
        if action == "run" and which(_program(target)):
            continue
        for linux, win in SWAPS:
            have, want = (linux, win) if windows else (win, linux)
            if action == have["action"] and target == have["target"]:
                if want["action"] == "run" and not which(_program(want["target"])):
                    continue
                tile["action"], tile["target"] = want["action"], want["target"]
                changed.append(f"{tile.get('label', '?')}: {target} -> {want['target']}")
                break
    return changed


def apply_firmware(sdkconfig: pathlib.Path, settings: dict[str, str]):
    """Write the board's settings into firmware/sdkconfig, so a later flash keeps them."""
    if not settings:
        return
    if sdkconfig.is_file():
        lines = sdkconfig.read_text(encoding="utf-8").splitlines()
    else:
        defaults = sdkconfig.with_name("sdkconfig.defaults")
        lines = defaults.read_text(encoding="utf-8").splitlines() if defaults.is_file() else []
    todo = dict(settings)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0] if "=" in line else ""
        if not key and line.startswith("# CONFIG_HUB_") and line.endswith(" is not set"):
            key = line[2:-len(" is not set")]
        if key in todo:
            lines[i] = f"{key}={todo.pop(key)}"
    lines += [f"{k}={v}" for k, v in todo.items()]
    sdkconfig.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- commands ------------------------------------------------------------------

def _ask_new_passphrase() -> str:
    while True:
        p = getpass.getpass(f"Passphrase for the file (at least {MIN_PASS} characters, hidden): ")
        if len(p) < MIN_PASS:
            print("Too short.")
            continue
        if getpass.getpass("Same again: ") != p:
            print("They didn't match.")
            continue
        return p


def default_path() -> pathlib.Path:
    """Next to the password database on the PAROOLID stick when it is plugged in."""
    user = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    for stick in (pathlib.Path(f"/run/media/{user}/PAROOLID"), pathlib.Path(f"/media/{user}/PAROOLID")):
        if stick.is_dir():
            return stick / DEFAULT_NAME
    print("PAROOLID stick isn't mounted (open it in Dolphin first), so the file goes here.")
    return pathlib.Path.cwd() / DEFAULT_NAME


def export(config_path: pathlib.Path, firmware: pathlib.Path, out: pathlib.Path, passphrase: str) -> dict:
    text = config_path.read_text(encoding="utf-8")
    cfg = tomlkit.parse(text).unwrap()
    secrets = []
    kr = _keyring()
    for service, user in secret_slots(cfg):
        try:
            value = kr.get_password(service, user)
        except Exception:
            value = None
        if value:
            secrets.append({"service": service, "user": user, "value": value})
    payload = {"version": 1, "made": dt.datetime.now().isoformat(timespec="seconds"),
               "from": f"{platform.system()} {platform.node()}", "config": text,
               "firmware": firmware_settings(firmware / "sdkconfig"), "secrets": secrets}
    tmp = out.with_name(out.name + ".osa")
    tmp.write_bytes(seal(payload, passphrase))
    tmp.replace(out)
    return payload


def do_import(blob: bytes, passphrase: str, config_path: pathlib.Path, firmware: pathlib.Path,
              windows: bool | None = None, which=shutil.which) -> tuple[dict, list[str]]:
    payload = unseal(blob, passphrase)
    windows = sys.platform == "win32" if windows is None else windows
    doc = tomlkit.parse(payload["config"])
    changed = adapt_shortcuts(doc, windows, which)
    if config_path.is_file():
        backup = config_path.with_name(f"config.toml.enne-importi-{dt.datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(config_path, backup)
    config_path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    apply_firmware(firmware / "sdkconfig", payload.get("firmware") or {})
    kr = _keyring()
    for s in payload.get("secrets") or []:
        kr.set_password(s["service"], s["user"], s["value"])
    return payload, changed


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("command", choices=["export", "import"])
    ap.add_argument("file", nargs="?", help=f"the backup file (export default: {DEFAULT_NAME} on the "
                                            "PAROOLID stick if plugged in, else here)")
    ap.add_argument("--config", help="companion config.toml")
    ap.add_argument("--firmware", help="firmware folder (default: ../firmware)")
    args = ap.parse_args()

    from .appdirs import firmware_dir
    from .__main__ import find_config

    here = pathlib.Path(__file__).resolve().parents[1]
    if args.command == "export":
        config_path = find_config(args.config)
        firmware = pathlib.Path(args.firmware) if args.firmware else firmware_dir(config_path)
        out = pathlib.Path(args.file) if args.file else default_path()
        print(f"Writing {out}")
        payload = export(config_path, firmware, out, _ask_new_passphrase())
        print(f"Saved: config.toml, {len(payload['firmware'])} board settings, "
              f"{len(payload['secrets'])} secrets ({', '.join(sorted({s['service'] for s in payload['secrets']}))}).")
        print("Keep the passphrase with your other passwords; without it the file can't be opened.")
        return

    if not args.file:
        ap.exit(2, "Which file? uv run deskhub-backup import <file>\n")
    config_path = pathlib.Path(args.config) if args.config else here / "config.toml"
    firmware = pathlib.Path(args.firmware) if args.firmware else here.parent / "firmware"
    blob = pathlib.Path(args.file).read_bytes()
    for attempt in range(3):
        try:
            payload, changed = do_import(blob, getpass.getpass("Passphrase (hidden): "), config_path, firmware)
            break
        except ValueError as e:
            print(e)
    else:
        sys.exit(1)
    print(f"Restored the setup made {payload['made']} on {payload['from']}:")
    print(f"  {config_path}")
    print(f"  {len(payload.get('firmware') or {})} board settings in {firmware / 'sdkconfig'}")
    print(f"  {len(payload.get('secrets') or [])} secrets in this PC's keyring")
    for c in changed:
        print(f"  shortcut {c}")
    print("\nNext: start it with this PC (uv run deskhub-setup startup), or run it now: uv run deskhub")


if __name__ == "__main__":
    main()
