"""Store the lab passwords and tokens the companion needs, in the system keyring
(KWallet on KDE, Windows Credential Manager on Windows). Nothing goes into
config.toml, so the file stays safe to share.

    uv run deskhub-secrets               # list what is stored (never the values)
    uv run deskhub-secrets set orbiit    # asks for the user name and password
    uv run deskhub-secrets set homeassistant
    uv run deskhub-secrets set pihole
    uv run deskhub-secrets remove pihole
"""
import argparse
import getpass
import sys

# name -> (what it is for, the fields asked for; a field ending in "!" is hidden)
SECRETS = {
    "orbiit": ("ORBIIT login, for the Lab page (same account as https://orbiit.home)",
               ["username", "password!"]),
    "homeassistant": ("Home Assistant long-lived access token (Profile > Security)",
                      ["token!"]),
    "pihole": ("Pi-hole admin password (Settings > Web interface / API)",
               ["password!"]),
}


def _service(name: str) -> str:
    return f"deskhub-{name}"


def get(name: str, field: str) -> str:
    """A stored value, or "" when it isn't there or there is no keyring."""
    try:
        import keyring

        return keyring.get_password(_service(name), field) or ""
    except Exception:
        return ""


def set_secret(name: str, values: dict[str, str]):
    import keyring

    for field, value in values.items():
        keyring.set_password(_service(name), field, value)


def remove(name: str) -> bool:
    import keyring

    found = False
    for field in SECRETS[name][1]:
        try:
            keyring.delete_password(_service(name), field.rstrip("!"))
            found = True
        except keyring.errors.PasswordDeleteError:
            pass
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", nargs="?", choices=["list", "set", "remove"], default="list")
    ap.add_argument("name", nargs="?", choices=list(SECRETS))
    args = ap.parse_args()
    if args.action == "list":
        for name, (what, fields) in SECRETS.items():
            have = all(get(name, f.rstrip("!")) for f in fields)
            print(f"{'stored ' if have else 'missing'}  {name:14} {what}")
        return
    if not args.name:
        sys.exit(f"Which one? {', '.join(SECRETS)}")
    if args.action == "remove":
        print("Removed." if remove(args.name) else "Nothing was stored.")
        return
    what, fields = SECRETS[args.name]
    print(what)
    values = {}
    for f in fields:
        field = f.rstrip("!")
        value = getpass.getpass(f"{field}: ") if f.endswith("!") else input(f"{field}: ")
        if not value.strip():
            sys.exit("Empty, nothing stored.")
        values[field] = value.strip()
    set_secret(args.name, values)
    print(f"Stored in the keyring. Restart the companion: systemctl --user restart deskhub-companion")


if __name__ == "__main__":
    main()
