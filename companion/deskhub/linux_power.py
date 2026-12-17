"""The PC's display power on Linux, so the board can sleep along with it.

Two D-Bus signals stand in for Windows' display-state notification:

- the session's screen saver (org.freedesktop.ScreenSaver, and GNOME's own) says
  ActiveChanged(true) when the screen locks or blanks, and false when it comes back;
- logind (org.freedesktop.login1) says PrepareForSleep(true) just before a suspend
  and PrepareForSleep(false) after it; PrepareForShutdown(true) before a shutdown or
  reboot, so the board goes dark with the PC instead of staying on. After a reboot
  the companion's first message wakes it again.

Each bus is watched on its own thread with jeepney, a pure-Python D-Bus client that
keyring already installs on Linux.
"""
import logging
import threading
from typing import Callable

log = logging.getLogger(__name__)

SCREENSAVER_INTERFACES = ("org.freedesktop.ScreenSaver", "org.gnome.ScreenSaver")


def _listen(bus: str, rules: list[tuple[str, str]], on_signal: Callable[[str, tuple], None]):
    """Call on_signal(member, body) for each (interface, member) signal on `bus`."""
    from jeepney import HeaderFields, MatchRule, message_bus
    from jeepney.io.blocking import Proxy, open_dbus_connection

    try:
        conn = open_dbus_connection(bus=bus)
    except Exception as e:  # no session bus (e.g. a plain ssh login) or no system bus
        log.warning("can't watch the PC's display power on the %s bus: %s", bus.lower(), e)
        return
    with conn:
        bus_proxy = Proxy(message_bus, conn)
        match_rules = []
        for interface, member in rules:
            rule = MatchRule(type="signal", interface=interface, member=member)
            bus_proxy.AddMatch(rule)
            match_rules.append(rule)
        try:
            while True:
                msg = conn.receive()
                if any(rule.matches(msg) for rule in match_rules):
                    on_signal(msg.header.fields.get(HeaderFields.member, ""), msg.body)
        except Exception as e:
            log.warning("stopped watching the %s bus: %s", bus.lower(), e)


def watch(on_change: Callable[[bool], None]) -> bool:
    """Start the watcher threads; on_change(asleep) runs on them. Returns whether
    jeepney is there to do it."""
    try:
        import jeepney  # noqa: F401
    except ImportError:
        log.warning("can't watch the PC's display power: the jeepney package is missing")
        return False

    def screensaver(member: str, body: tuple):
        if body:
            on_change(bool(body[0]))

    def logind(member: str, body: tuple):
        if body:
            on_change(bool(body[0]))

    threading.Thread(target=_listen, name="pc-power-session", daemon=True,
                     args=("SESSION", [(i, "ActiveChanged") for i in SCREENSAVER_INTERFACES], screensaver)).start()
    threading.Thread(target=_listen, name="pc-power-system", daemon=True,
                     args=("SYSTEM", [("org.freedesktop.login1.Manager", "PrepareForSleep"),
                                     ("org.freedesktop.login1.Manager", "PrepareForShutdown")], logind)).start()
    return True
