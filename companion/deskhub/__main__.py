"""Desk hub companion: streams PC data to the hub and runs its commands.

    uv run python -m deskhub [--config path/to/config.toml] [--verbose]
"""
import argparse
import asyncio
import json
import logging
import os
import pathlib
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor

import websockets

from . import audio_state
from .apps import apps_message, load_apps, logo_frames
from .lab import HomeAssistant, Lab, Mirror
from .antigravity_usage import AntigravityUsage, antigravity_installed
from .calendar_feed import fetch_events
from .claude_alerts import ClaudeAlerts
from .claude_map import ClaudeMap
from .claude_usage import ClaudeUsage
from .codex_usage import CodexUsage, codex_home
from .media import Media
from .netstats import NetStats
from .pages import enabled_pages, home_grid, home_message, layout_message, pc_sleep_mode
from .pc_power import PowerWatch
from .printer import PrinterService
from .shortcuts import hub_view, lit_message, load_tiles, run_tile
from .stats import Stats
from .custom_games import CustomGames, load_games
from .steam import Steam, steam_installed

log = logging.getLogger("deskhub")

CALENDAR_REFRESH_S = 600
PRINTER_TICK_S = 2
PRINTER_KEEPALIVE_S = 30
STEAM_TICK_S = 2
STEAM_KEEPALIVE_S = 60
NET_TICK_S = 2
SPEEDTEST_MIN_GAP_S = 120
GITHUB_TICK_S = 30


LOG_FILE = pathlib.Path.home() / ".deskhub" / "companion.log"
_instance_mutex = None


LOCK_FILE = pathlib.Path.home() / ".deskhub" / "companion.lock"


def single_instance(lock_file: pathlib.Path | None = None) -> bool:
    """True if no other companion runs for this user (a named Windows mutex; elsewhere
    an flock on ~/.deskhub/companion.lock, which the OS drops when the process ends)."""
    global _instance_mutex
    if sys.platform != "win32":
        import fcntl

        path = lock_file or LOCK_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        f = open(path, "a+")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()}\n")
        f.flush()
        _instance_mutex = f
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    _instance_mutex = kernel32.CreateMutexW(None, False, "Local\\DeskHubCompanion")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def release_instance():
    """Let another companion start (before restarting this one)."""
    global _instance_mutex
    if _instance_mutex and sys.platform != "win32":
        _instance_mutex.close()   # closing the file drops the flock
        _instance_mutex = None
    if _instance_mutex:
        import ctypes

        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(_instance_mutex))
        _instance_mutex = None


def find_config(arg: str | None) -> pathlib.Path:
    from .appdirs import FROZEN, default_config

    candidates = [pathlib.Path(arg)] if arg else [default_config()] if FROZEN else [
        pathlib.Path.cwd() / "config.toml",
        default_config(),
    ]
    for p in candidates:
        if p.is_file():
            return p
    sys.exit("config.toml not found. Copy config.example.toml to config.toml and edit it.")


def media_ignore(cfg: dict) -> list[str]:
    """[media] ignore = ["firefox"]: players the Media page never shows (Linux)."""
    ignore = (cfg.get("media") or {}).get("ignore") or []
    return [ignore] if isinstance(ignore, str) else list(ignore)


def pick_ai(agent: str, claude: dict | None, codex: dict | None, antigravity: dict | None = None) -> dict:
    """The AI page message. "auto" shows whichever agent was active last (Claude on a tie)."""
    snaps = {"claude": claude, "codex": codex, "antigravity": antigravity}
    if agent in snaps and snaps[agent] is not None:
        provider = agent
    else:
        available = [(name, snap) for name, snap in snaps.items() if snap is not None]
        if not available:
            return {"type": "ai", "provider": "claude", "limits": {}, "today": {"tokens": 0, "output": 0, "messages": 0},
                    "block": {"active": False}, "last_hour": 0, "days": [0] * 7, "models": [], "last_active": 0}
        provider, _ = max(available, key=lambda kv: kv[1].get("last_active", 0))
    return {**snaps[provider], "type": "ai", "provider": provider}


def _steam_key(msg: dict) -> dict:
    """The Steam message without the session clock, which the board counts itself."""
    playing = msg.get("playing")
    return {**msg, "playing": {k: v for k, v in playing.items() if k != "session_s"} if playing else None}


class TokenRefused(Exception):
    """The hub closed the socket at hello, which is how it answers a wrong token."""


class Companion:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        hub = cfg.get("hub", {})
        self.host = hub.get("host", "deskhub.local")
        self.url = f"ws://{self.host}/ws"
        self.on_status = None   # (connected, detail) -> None, e.g. the tray icon
        self.token = hub.get("token", "")
        self.stats = Stats()
        self.media = Media(ignore=media_ignore(cfg))
        self.servers = None     # Plex / Jellyfin: their own section on the Media page
        if cfg.get("media_servers") or (cfg.get("media") or {}).get("servers"):
            from .media_server import MediaServers, build_servers, configured_media

            srv_entries, srv_users = configured_media(cfg)
            servers = build_servers(srv_entries)
            if servers:
                self.servers = MediaServers(servers, srv_users)
                log.info("media servers: %s", ", ".join(f"{s.name} ({s.url})" for s in servers))
        self.tiles = load_tiles(cfg)
        self.apps = load_apps(cfg)
        self.app_frames = None   # logos, read once on the first connect
        self.ha = HomeAssistant(cfg)
        self.lab = Lab(cfg)
        from .lab import PiHole
        self.pihole = PiHole(self.lab, cfg)
        from .vpn import Vpn
        self.vpn = Vpn(self.lab, cfg)
        from .lab import LabAlarm
        self.lab_alarm = LabAlarm(self.lab)
        from .dev import Dev
        self.dev = Dev(cfg)
        self.mirror = Mirror(cfg)
        self.mirror_on = False   # the board's Mirror page is open
        self.tiles_loop_on = False
        # Core Audio calls need COM, so they run on one dedicated thread.
        self.audio_pool = ThreadPoolExecutor(1, thread_name_prefix="audio", initializer=audio_state.com_thread)
        self.lit_msg = None
        self.events: list[dict] = []
        self.claude_msg = None
        self._init_ai(cfg)
        ccfg = cfg.get("claude", {})
        self.alerts = (ClaudeAlerts(idle_after=float(ccfg.get("idle_alert_seconds", 30)))
                       if ccfg.get("alerts", True) else None)
        self.work_map = ClaudeMap()   # the Map page: what the latest Claude Code session is doing
        self.printer_msg = None
        custom = CustomGames(load_games(cfg))
        use_steam = bool(cfg.get("steam", {}).get("enabled", True))
        web = None
        if use_steam:
            from .steam_web import SteamWeb, get_key

            key = get_key()  # optional, from `deskhub-setup` (Games step)
            if key:
                web = SteamWeb(key)
                log.info("Steam Web API: friends and playtime on")
        self.steam = (Steam(custom=custom, use_steam=use_steam, web=web)
                      if use_steam or custom.games else None)
        self.steam_msg = None
        self.net = self._new_net(cfg)
        self.net_msg = None
        self.speedtest_at = -SPEEDTEST_MIN_GAP_S
        self.github = None
        gcfg = cfg.get("github", {})
        if gcfg.get("enabled", True) and (any(g["widget"] == "github" for g in home_grid(cfg))
                                          or "github" in enabled_pages(cfg)):
            from .github import GitHub, get_token

            from .dev import token as dev_token
            token = get_token() or dev_token()  # `deskhub-setup github`, else the `gh` login
            if token:
                self.github = GitHub(token, accent=str(gcfg.get("colors", "green")).lower() == "accent")
            else:
                log.info("the GitHub widget or page is on but no token is saved; run: uv run deskhub-setup github")
        self.connected_once = False
        self.ws = None
        self.loop = None
        self.pc_asleep = False
        self.power = PowerWatch(self.on_pc_power) if pc_sleep_mode(cfg) != "none" else None

    def on_pc_power(self, asleep: bool):
        """From the power-watch thread: tell the board the PC's display slept or woke."""
        self.pc_asleep = asleep
        if self.loop is None:
            return
        fut = asyncio.run_coroutine_threadsafe(self.send({"type": "pc_power", "asleep": asleep}), self.loop)
        try:
            # Before a suspend the network goes down soon after this returns.
            fut.result(timeout=2)
        except Exception:
            pass

    def status(self, connected: bool, detail: str):
        if self.on_status:
            try:
                self.on_status(connected, detail)
            except Exception as e:
                log.debug("status callback failed: %s", e)

    async def send(self, msg: dict | bytes):
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send(msg if isinstance(msg, bytes) else json.dumps(msg, separators=(",", ":")))
        except websockets.ConnectionClosed:
            pass

    # ---- producers --------------------------------------------------------

    async def stats_loop(self):
        while True:
            await self.send(self.stats.sample())
            await asyncio.sleep(1)

    async def media_loop(self):
        await self.media.start()
        while True:
            try:
                msg, art = await self.media.snapshot()
                if art:
                    await self.send(art)
                await self.send(msg)
            except Exception as e:
                log.debug("media poll failed: %s", e)
            await asyncio.sleep(1)

    async def media_server_send_loop(self):
        """The server section, once a second (the cover first, so the message names it)."""
        while True:
            try:
                art = await asyncio.to_thread(self.servers.art)
                if art:
                    await self.send(art)
                await self.send(self.servers.message())
            except Exception as e:
                log.debug("media server message failed: %s", e)
            await asyncio.sleep(1)

    async def media_server_loop(self):
        while True:
            try:
                await asyncio.to_thread(self.servers.poll)
            except Exception as e:
                log.warning("media server poll failed: %s", e)
            await asyncio.sleep(self.servers.interval())

    def _init_ai(self, cfg: dict):
        live = None
        if cfg.get("claude", {}).get("live_limits", True):
            from .claude_live import LiveLimits
            live = LiveLimits()
            log.info("live Claude limits enabled")
        self.agent = cfg.get("ai", {}).get("agent", "auto")
        if self.agent not in ("auto", "claude", "codex", "antigravity"):
            log.warning("[ai] agent = %r is not auto, claude, codex or antigravity; using auto", self.agent)
            self.agent = "auto"
        self.claude = ClaudeUsage(live=live) if self.agent in ("auto", "claude") else None
        codex_cfg = cfg.get("codex", {})
        c_home = codex_home(codex_cfg.get("home", ""))
        self.codex = CodexUsage(c_home) if self.agent == "codex" or (
            self.agent == "auto" and c_home.is_dir()) else None
        ag_cfg = cfg.get("antigravity", {})
        ag_home = str(ag_cfg.get("home", ""))
        if self.agent == "antigravity" or (self.agent == "auto" and antigravity_installed(ag_home)):
            ag_live = None
            if ag_cfg.get("live_limits", True):
                from .antigravity_live import AntigravityLive
                ag_live = AntigravityLive()
            self.antigravity = AntigravityUsage(ag_home, live=ag_live)
        else:
            self.antigravity = None

    def ai_snapshot(self) -> dict:
        claude = self.claude.snapshot() if self.claude else None
        codex = self.codex.snapshot() if self.codex else None
        antigravity = self.antigravity.snapshot() if self.antigravity else None
        return pick_ai(self.agent, claude, codex, antigravity)

    async def tiles_loop(self):
        """Light up toggle tiles (mic and speaker mute) to match Windows."""
        while True:
            await self.refresh_lit()
            await asyncio.sleep(1)

    async def refresh_lit(self):
        try:
            states = await asyncio.get_running_loop().run_in_executor(self.audio_pool, audio_state.read_states)
        except Exception as e:
            log.warning("tile states failed: %s", e)
            return
        msg = lit_message(self.tiles, states)
        if msg != self.lit_msg:
            self.lit_msg = msg
            await self.send(msg)

    async def claude_loop(self):
        while True:
            try:
                self.claude_msg = await asyncio.to_thread(self.ai_snapshot)
                await self.send(self.claude_msg)
            except Exception as e:
                log.warning("AI usage failed: %s", e)
            await asyncio.sleep(5)

    async def alerts_loop(self):
        while True:
            try:
                msg = await asyncio.to_thread(self.alerts.poll)
                if msg:
                    await self.send(msg)
            except Exception as e:
                log.warning("claude alerts failed: %s", e)
            await asyncio.sleep(1)

    async def map_loop(self):
        while True:
            try:
                msg = await asyncio.to_thread(self.work_map.poll)
                # Not connected: the session sends work_map.msg once it connects.
                if msg and getattr(self, "ws", None):
                    await self.send(msg)
            except Exception as e:
                log.warning("work map failed: %s", e)
            await asyncio.sleep(1)

    def events_message(self) -> dict:
        # "days" lets the hub say how far ahead it looked ("No more events in the next 7 days").
        days = int(self.cfg.get("calendar", {}).get("days", 7))
        return {"type": "events", "events": self.events, "days": days}

    async def calendar_loop(self):
        cal = self.cfg.get("calendar", {})
        feeds, days = cal.get("feeds", []), int(cal.get("days", 7))
        while True:
            self.events = await fetch_events(feeds, days)
            log.info("calendar: %d upcoming events", len(self.events))
            await self.send(self.events_message())
            await asyncio.sleep(CALENDAR_REFRESH_S)

    async def printer_loop(self):
        service = PrinterService(self.cfg.get("printers", []))
        if not service.workers:
            return
        service.start()
        sent_at = 0.0
        try:
            while True:
                msg = service.message()
                now = asyncio.get_running_loop().time()
                # Send on change (checked every 2 s) and at least every 30 s.
                if msg != self.printer_msg or now - sent_at >= PRINTER_KEEPALIVE_S:
                    self.printer_msg = msg
                    sent_at = now
                    await self.send(msg)
                await asyncio.sleep(PRINTER_TICK_S)
        finally:
            service.stop()  # lets each printer connection close cleanly on exit

    async def steam_loop(self):
        if not (self.steam.use_steam and steam_installed()) and not self.steam.custom.games:
            return
        sent_at = 0.0
        last = None
        while True:
            try:
                msg = await asyncio.to_thread(self.steam.snapshot)
                self.steam_msg = msg
                key = _steam_key(msg)
                now = asyncio.get_running_loop().time()
                if key != last or now - sent_at >= STEAM_KEEPALIVE_S:
                    last, sent_at = key, now
                    await self.send(msg)
                for frame in await asyncio.to_thread(self.steam.frames):
                    await self.send(frame)
            except Exception as e:
                log.warning("steam poll failed: %s", e)
            await asyncio.sleep(STEAM_TICK_S)

    @staticmethod
    def _new_net(cfg: dict):
        icfg = cfg.get("internet", {})
        net_shown = "internet" in enabled_pages(cfg) or any(g["widget"] == "internet" for g in home_grid(cfg))
        return (NetStats(show_ip=bool(icfg.get("show_ip", False)))
                if icfg.get("enabled", True) and net_shown else None)

    def _start_net(self):
        asyncio.create_task(self.net_loop())
        hours = float(self.cfg.get("internet", {}).get("speedtest_hours", 0))
        if hours > 0:
            asyncio.create_task(self.speedtest_schedule(hours))

    async def net_loop(self):
        while True:
            try:
                await asyncio.to_thread(self.net.tick)
                self.net_msg = self.net.message()
                await self.send(self.net_msg)
            except Exception as e:
                log.warning("net stats failed: %s", e)
            await asyncio.sleep(NET_TICK_S)

    async def github_loop(self):
        while True:
            try:
                msg = await asyncio.to_thread(self.github.poll)
                if msg:
                    await self.send(msg)
            except Exception as e:
                log.warning("github poll failed: %s", e)
            await asyncio.sleep(GITHUB_TICK_S)

    async def panel_loop(self, source, every: float, name: str):
        """Home Assistant or Lab tiles: poll, send when they change."""
        source.wake = asyncio.Event()
        while True:
            try:
                msg = await asyncio.to_thread(source.poll)
                if msg:
                    await self.send(msg)
                for frame in getattr(source, "take_frames", lambda: [])():
                    await self.send(frame)   # a person's map, the VPN map
            except Exception as e:
                log.warning("%s poll failed: %s", name, e)
            try:
                await asyncio.wait_for(source.wake.wait(), every)
            except asyncio.TimeoutError:
                pass
            source.wake.clear()

    async def mirror_loop(self):
        """While the board shows the Mirror page, forward the LED panel's frames."""
        failing = False
        while True:
            if not self.mirror_on or self.ws is None:
                await asyncio.sleep(0.5)
                continue
            try:
                frame = await asyncio.to_thread(self.mirror.frame)
                if frame:
                    await self.send(frame)
                failing = False
            except Exception as e:
                if not failing:
                    log.info("mirror: %s", e)
                failing = True
                await asyncio.sleep(2)
            await asyncio.sleep(0.1)

    async def speedtest(self):
        """Run a speed test now (at most one at a time, one per two minutes)."""
        now = time.monotonic()
        if not self.net or self.net.testing or now - self.speedtest_at < SPEEDTEST_MIN_GAP_S:
            return
        self.speedtest_at = now
        task = asyncio.create_task(asyncio.to_thread(self.net.run_speedtest))
        await asyncio.sleep(0)  # let the thread flag testing = True
        while not self.net.testing and not task.done():
            await asyncio.sleep(0.05)
        self.net_msg = self.net.message()
        await self.send(self.net_msg)
        await task
        self.net_msg = self.net.message()
        await self.send(self.net_msg)

    async def speedtest_schedule(self, hours: float):
        while True:
            await asyncio.sleep(hours * 3600)
            await self.speedtest()

    # ---- settings page ----------------------------------------------------

    async def reload(self, cfg: dict, changed: list[str]) -> list[str]:
        """Take new settings from the settings page: pages, Home, tiles, display and
        hot-reloadable options go to the board now. Returns notes on what needs a restart."""
        old = self.cfg
        self.cfg = cfg
        notes = []
        if getattr(self, "media", None) is not None:
            self.media.ignore = media_ignore(cfg)
        if "tiles" in changed:
            self.tiles = load_tiles(cfg)
            self.lit_msg = None
            await self.send(hub_view(self.tiles))
            if any(t["state"] for t in self.tiles):
                if self.tiles_loop_on:
                    await self.refresh_lit()
                else:
                    notes.append("Restart the companion for shortcut buttons that light up to follow Windows.")
        net_enabled_changed = ("services" in changed and
                               bool((cfg.get("internet") or {}).get("enabled", True)) !=
                               bool((old.get("internet") or {}).get("enabled", True)))
        if "pages" in changed or "display" in changed or net_enabled_changed:
            await self.send(layout_message(cfg))
        if "home" in changed or "pages" in changed or net_enabled_changed:
            await self.send(home_message(cfg))
        if self.net is None and ("pages" in changed or "home" in changed or "services" in changed):
            self.net = self._new_net(cfg)
            if self.net:
                self._start_net()
        if "pages" in changed:
            # Pages whose data comes from loops started at launch.
            added = set(enabled_pages(cfg)) - set(enabled_pages(old))
            needs = sorted(added & {"printer", "games", "github"})
            if needs:
                from .pages import PAGE_LABELS

                names = " and ".join(PAGE_LABELS[p] for p in needs)
                notes.append(f"Restart the companion so {names} gets its data.")
        if "services" in changed:
            if (cfg.get("ai") != old.get("ai") or cfg.get("codex") != old.get("codex")
                    or cfg.get("antigravity") != old.get("antigravity")
                    or (cfg.get("claude") or {}).get("live_limits", True) != (old.get("claude") or {}).get("live_limits", True)):
                self._init_ai(cfg)
                self.claude_msg = await asyncio.to_thread(self.ai_snapshot)
                await self.send(self.claude_msg)
            old_cc, new_cc = old.get("claude") or {}, cfg.get("claude") or {}
            if self.alerts and new_cc.get("alerts", True):
                self.alerts.idle_after = float(new_cc.get("idle_alert_seconds", 30))
            if int((cfg.get("calendar") or {}).get("days", 7)) != int((old.get("calendar") or {}).get("days", 7)):
                feeds = (cfg.get("calendar") or {}).get("feeds", [])
                days = int((cfg.get("calendar") or {}).get("days", 7))
                self.events = await fetch_events(feeds, days)
                await self.send(self.events_message())
            if self.net:
                self.net.show_ip = bool((cfg.get("internet") or {}).get("show_ip", False))
            restart_reasons = []
            if (cfg.get("hub") or {}).get("host", "deskhub.local") != (old.get("hub") or {}).get("host", "deskhub.local"):
                restart_reasons.append("board address")
            if bool(new_cc.get("alerts", True)) != bool(old_cc.get("alerts", True)):
                restart_reasons.append("waiting alerts")
            old_ic, new_ic = old.get("internet") or {}, cfg.get("internet") or {}
            if (bool(new_ic.get("enabled", True)) != bool(old_ic.get("enabled", True))
                    or float(new_ic.get("speedtest_hours", 0)) != float(old_ic.get("speedtest_hours", 0))):
                restart_reasons.append("Internet")
            if (bool((cfg.get("steam") or {}).get("enabled", True)) != bool((old.get("steam") or {}).get("enabled", True))
                    or (cfg.get("game_presets") or {}) != (old.get("game_presets") or {})):
                restart_reasons.append("games")
            if (cfg.get("github") or {}).get("colors", "green") != (old.get("github") or {}).get("colors", "green"):
                restart_reasons.append("GitHub colors")
            if restart_reasons:
                notes.append(f"Restart the companion to apply the new {', '.join(restart_reasons)} settings.")
        if "display" in changed and (pc_sleep_mode(cfg) == "none") != (pc_sleep_mode(old) == "none"):
            notes.append("Restart the companion for the new PC sleep setting.")
        return notes

    def reload_threadsafe(self, cfg: dict, changed: list[str]) -> list[str]:
        if self.loop is None:
            self.cfg = cfg
            return []
        return asyncio.run_coroutine_threadsafe(self.reload(cfg, changed), self.loop).result(timeout=10)

    # ---- hub commands -----------------------------------------------------

    async def handle(self, raw):
        if isinstance(raw, bytes):
            return
        msg = json.loads(raw)
        kind = msg.get("type")
        if kind == "media":
            await self.media.command(msg.get("cmd", ""), int(msg.get("value", 0)))
        elif kind == "media_server" and self.servers:
            await asyncio.to_thread(self.servers.command, msg.get("cmd", ""), int(msg.get("value", 0)))
        elif kind == "alert_action" and self.alerts:
            sid, action = str(msg.get("id", "")), msg.get("action")
            if action == "dismiss":
                self.alerts.dismiss(sid)
            elif action == "focus":
                await asyncio.to_thread(self.alerts.focus, sid)
        elif kind == "speedtest" and self.net:
            asyncio.create_task(self.speedtest())
        elif kind == "steam_open" and self.steam:
            await asyncio.to_thread(self.steam.open_library)
        elif kind == "steam_launch" and self.steam:
            await asyncio.to_thread(self.steam.launch, int(msg.get("appid", 0)))
        elif kind == "panel_tap" and msg.get("page") == "ha":
            try:
                await asyncio.to_thread(self.ha.tap, int(msg.get("id", -1)))
                if getattr(self.ha, "wake", None):
                    self.ha.wake.set()
            except Exception as e:
                log.warning("home assistant tap failed: %s", e)
        elif kind == "pihole":
            try:
                await asyncio.to_thread(self.pihole.command, str(msg.get("cmd", "")))
                self.pihole.wake.set()
            except Exception as e:
                log.warning("Pi-hole %s failed: %s", msg.get("cmd"), e)
        elif kind == "vpn":
            self.vpn.command(str(msg.get("cmd", "")))
            if getattr(self.vpn, "wake", None):
                self.vpn.wake.set()
        elif kind in ("ha_set", "ha_key"):
            try:
                i = int(msg.get("id", -1))
                if kind == "ha_set":
                    await asyncio.to_thread(self.ha.set_light, i, msg)
                else:
                    await asyncio.to_thread(self.ha.key, i, str(msg.get("key", "")))
                if getattr(self.ha, "wake", None):
                    self.ha.wake.set()
            except Exception as e:
                log.warning("home assistant %s failed: %s", kind, e)
        elif kind == "mirror":
            self.mirror_on = bool(msg.get("on"))
            self.mirror.forget()
        elif kind == "app":
            i = int(msg.get("id", -1))
            if 0 <= i < len(self.apps):
                try:
                    await asyncio.to_thread(run_tile, self.apps[i])
                except Exception as e:
                    log.warning("app %r failed: %s", self.apps[i]["label"], e)
        elif kind == "shortcut":
            i = int(msg.get("id", -1))
            if 0 <= i < len(self.tiles):
                try:
                    if self.tiles[i]["action"] == "mic":
                        log.info("shortcut %r: mic", self.tiles[i]["label"])
                        await asyncio.get_running_loop().run_in_executor(self.audio_pool, audio_state.toggle_mic)
                        await self.refresh_lit()
                        return
                    pending = run_tile(self.tiles[i], self.media)
                    if pending is not None:
                        await pending
                except Exception as e:
                    log.warning("shortcut %d failed: %s", i, e)

    async def session(self):
        async with websockets.connect(self.url, max_size=2**20, ping_interval=10,
                                      ping_timeout=10, open_timeout=10) as ws:
            try:
                await ws.send(json.dumps({"type": "hello", "token": self.token}))
                reply = json.loads(await asyncio.wait_for(ws.recv(), 10))
            except websockets.ConnectionClosed:
                # The firmware answers a wrong token by closing the socket, with no reply.
                raise TokenRefused() from None
            if reply.get("type") != "hello_ok":
                raise RuntimeError(f"hub refused hello: {reply}")
            log.info("connected to hub (firmware %s)", reply.get("version", "?"))
            self.connected_once = True
            peer = ws.remote_address[0] if ws.remote_address else ""
            self.status(True, f"connected to {self.host}" + (f" ({peer})" if peer else ""))
            self.ws = ws
            # Everything the hub keeps in RAM, resent after each (re)connect.
            await self.send(layout_message(self.cfg))
            await self.send({"type": "pc_power", "asleep": self.pc_asleep})
            await self.send(home_message(self.cfg))
            await self.send(hub_view(self.tiles))
            await self.send(apps_message(self.apps))
            for panel in (self.ha, self.lab, self.dev, self.pihole, self.vpn, self.lab_alarm):
                if panel.msg:
                    await self.send(panel.msg)
            for frame in self.ha.all_frames() + self.vpn.all_frames():
                await self.send(frame)
            if self.apps:
                if self.app_frames is None:
                    self.app_frames = await asyncio.to_thread(logo_frames, self.apps)
                for frame in self.app_frames:
                    await self.send(frame)
            if self.lit_msg:
                await self.send(self.lit_msg)
            await self.send(self.events_message())
            if self.claude_msg:
                await self.send(self.claude_msg)
            if self.alerts and self.alerts.msg:
                await self.send(self.alerts.msg)
            work_map = getattr(self, "work_map", None)
            if work_map and work_map.msg:
                await self.send(work_map.msg)
            if self.printer_msg:
                await self.send(self.printer_msg)
            if self.net_msg:
                await self.send(self.net_msg)
            if self.github and self.github.msg:
                await self.send(self.github.msg)
            if self.steam_msg and self.steam:
                await self.send(self.steam_msg)
                for frame in await asyncio.to_thread(self.steam.all_frames):
                    await self.send(frame)
            if self.servers:
                if self.servers.current_art():
                    await self.send(self.servers.current_art())
                await self.send(self.servers.message())
            else:
                await self.send({"type": "media_server", "configured": False})
            art = self.media.current_art()
            if art:
                await self.send(art)
            async for raw in ws:
                try:
                    await self.handle(raw)
                except Exception as e:
                    log.warning("bad message from hub: %s", e)

    async def run(self):
        self.loop = asyncio.get_running_loop()
        if self.power:
            self.power.start()
        asyncio.create_task(self.stats_loop())
        asyncio.create_task(self.media_loop())
        if self.servers:
            asyncio.create_task(self.media_server_loop())
            asyncio.create_task(self.media_server_send_loop())
        asyncio.create_task(self.calendar_loop())
        asyncio.create_task(self.claude_loop())
        if any(t["state"] for t in self.tiles):
            self.tiles_loop_on = True
            asyncio.create_task(self.tiles_loop())
        if self.alerts:
            asyncio.create_task(self.alerts_loop())
        if getattr(self, "work_map", None) is None:
            self.work_map = ClaudeMap()
        asyncio.create_task(self.map_loop())
        if "printer" in enabled_pages(self.cfg):
            asyncio.create_task(self.printer_loop())
        if self.steam:
            asyncio.create_task(self.steam_loop())
        if self.github:
            asyncio.create_task(self.github_loop())
        from .remote_sessions import RemoteSessions, remotes
        for conf in remotes(self.cfg):
            # Claude Code sessions on a home server, see remote_sessions.py
            RemoteSessions(conf, on_usage=self.claude.set_remote if self.claude else None).start()
        if self.ha.enabled:
            asyncio.create_task(self.panel_loop(self.ha, 3, "home assistant"))
        if self.lab.enabled:
            asyncio.create_task(self.panel_loop(self.lab, 60, "lab"))
        if self.lab_alarm.enabled:
            asyncio.create_task(self.panel_loop(self.lab_alarm, 30, "lab alarm"))
        if self.pihole.enabled:
            asyncio.create_task(self.panel_loop(self.pihole, 30, "pi-hole"))
        if self.vpn.enabled:
            asyncio.create_task(self.panel_loop(self.vpn, 10, "vpn"))
        if self.dev.enabled:
            asyncio.create_task(self.panel_loop(self.dev, 120, "dev"))
        if self.mirror.enabled:
            asyncio.create_task(self.mirror_loop())
        if self.net:
            self._start_net()
        delay = 2
        refused = False     # the wrong-token warning is logged loudly once, then quietly
        while True:
            looking = f"looking for {self.host}"
            try:
                await self.session()
                delay = 2
            except TokenRefused:
                unset = self.token in ("", "change-me")
                log.log(logging.INFO if refused else logging.WARNING,
                        "%s is there but turned the companion away: the token in config.toml %s. "
                        "Run deskhub-setup, or copy the board's \"Companion token\" into [hub] token. Retrying in %ds",
                        self.host, "was never set" if unset else "doesn't match the board's", delay)
                refused = True
                looking = f"{self.host} refused the token ({'not set' if unset else 'wrong'} in config.toml)"
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException, RuntimeError) as e:
                log.info("hub not reachable at %s (%s), retrying in %ds", self.url, e, delay)
            finally:
                self.ws = None
                self.status(False, looking)
            # A link that came up and later dropped (e.g. the hub rebooted) retries fast.
            if self.connected_once:
                self.connected_once = False
                delay = 2
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config")
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--log", help=f"log to this file (default when started hidden: {LOG_FILE})")
    ap.add_argument("--tray", action="store_true", help="show an icon in the notification area")
    args = ap.parse_args()
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    level = logging.DEBUG if args.verbose else logging.INFO
    # Started hidden (pythonw, e.g. from the login shortcut) there's no console to log to.
    log_file = pathlib.Path(args.log) if args.log else LOG_FILE if sys.stderr is None else None
    if log_file:
        from logging.handlers import RotatingFileHandler

        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
        logging.basicConfig(level=level, format=fmt, handlers=[handler])
    else:
        logging.basicConfig(level=level, format=fmt)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not single_instance():
        # Two companions would keep knocking each other off the board.
        log.error("the companion is already running (maybe started with %s); not starting another",
                  "Windows" if sys.platform == "win32" else "systemd: systemctl --user status deskhub-companion")
        sys.exit("The Desk Hub companion is already running. Stop that one first.")
    path = find_config(args.config)
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    log.info("using %s", path)
    companion = Companion(cfg)
    settings = None

    def restart():
        # A fresh process re-reads config.toml and rebuilds everything cleanly.
        log.info("restarting")
        release_instance()
        if settings:
            settings.carry_over()
        subprocess.Popen([sys.executable, "-m", "deskhub", *sys.argv[1:]], cwd=os.getcwd())
        os._exit(0)

    try:
        from .configurator import Configurator

        # The settings page (tray > Settings, or `deskhub-config`), on 127.0.0.1 only.
        # It can restart the companion when it runs hidden or with the tray icon, not in a terminal.
        settings = Configurator(path.resolve(), on_apply=companion.reload_threadsafe,
                                on_restart=restart if args.tray or sys.stderr is None else None)
        settings.start()
    except Exception as e:
        log.warning("settings page unavailable: %s", e)
    if args.tray:
        from .tray import Tray

        def quit_():
            log.info("quit from the tray")
            os._exit(0)

        def open_settings():
            import webbrowser

            if settings:
                webbrowser.open(settings.url)
            else:
                os.startfile(path.resolve())

        tray = Tray(path.resolve(), log_file, restart, quit_, on_settings=open_settings)
        if tray.start():
            companion.on_status = tray.set_status
    try:
        asyncio.run(run_until_stopped(companion))
    except KeyboardInterrupt:
        pass


async def run_until_stopped(companion):
    """Run the companion; on SIGTERM put the board to sleep first, then exit.

    On Linux, shutting down or restarting the PC first ends the desktop session, and
    systemd stops the companion with SIGTERM before logind ever announces the
    shutdown. Without this the board would stay lit with stale data. A plain restart
    of the companion wakes the board again with its first message.
    """
    import signal

    main_task = asyncio.current_task()

    async def farewell():
        # Send while the link is still open: cancelling first would close the
        # websocket on the way out, and the message would go nowhere.
        try:
            if pc_sleep_mode(companion.cfg) != "none" and companion.ws is not None:
                await asyncio.wait_for(companion.send({"type": "pc_power", "asleep": True}), 2)
                log.info("stopping: told the board to go dark")
            else:
                log.info("stopping: the board isn't connected, nothing to tell it")
        except Exception as e:
            log.info("stopping: couldn't tell the board to go dark (%s)", e)
        finally:
            main_task.cancel()

    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, lambda: asyncio.ensure_future(farewell()))
    try:
        await companion.run()
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    main()
