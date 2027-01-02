# Changelog

What changed in each release of the companion and firmware. The Release workflow
uses a version's section as its GitHub release notes; a version with no section
gets notes generated from the commits instead.

Add entries under **Unreleased** as changes land. When releasing, rename it to the
new version and date (`## [0.2.0] - 2026-12-15`) and start a fresh Unreleased above it.
Group bullets under Added, Changed, Fixed or Removed, written for people using the hub.

## [Unreleased]

### Added

- Claude Code sessions on another machine (`[[claude.remote]]`): their tokens count on the AI page and Home too. Copy `claude_usage.py` next to `session_stream.py` there.
- The work map and alerts show the git branch of those sessions, to tell them apart.
- Stats page, VPN view (PC | Internet | Pi-hole | VPN): who is connected to your WireGuard servers and from where on a satellite map, their speeds and the last 24 hours. Tap the map to change the area. It appears when `[lab] orbiit` is set and ORBIIT watches WireGuard; locations are a guess from the IP address ([DB-IP](https://db-ip.com)), map pictures are NASA Blue Marble and [EOxCloudless](https://cloudless.eox.at) by EOX IT Services GmbH (contains modified Copernicus Sentinel data 2016, CC BY 4.0). Needs new firmware.

### Fixed

- A Claude Code session that ended its turn with background commands still running shows as working, not as finished and waiting for you. Run `install_claude.py hooks` again.
- The work map keeps showing a busy session when another one finishes later.

## [0.2.0] - 2026-12-14

### Added

- Google Antigravity on the AI page and Home widget, next to Claude Code and Codex: tokens, models, 5-hour windows and 7-day history from the Antigravity app, IDE and CLI (counts only, never message contents), plus account-wide remaining quota and reset times for the Gemini and Claude/GPT pools from `agy /usage`. Needs new firmware.
- The idle screen timeout (`[display] screen_off_minutes`) applies to the board right away from `deskhub-setup screen` or the settings page, without reflashing. Needs new firmware once.
- `deskhub-shortcuts` and `deskhub-startup` commands (`deskhub-install` still works). `deskhub-games` can match a game by text in its command line.
- An installed or portable release can change Wi-Fi, city and units and build the firmware when the Desk Hub repo is on the PC: give the folder on the settings page's Wi-Fi, city and units tab, or as `[firmware] path` in `config.toml`.
- When Claude Code has signed the `claude` CLI out, the AI page and Home widget say so in place of "No data yet", and the log says how to sign in again. Needs new firmware.
- Settings page: a status selector on shortcut tiles, a match field for games, folder checks for Codex and Antigravity, and adding and removing Plex and Jellyfin servers.

### Changed

- Live Claude limits are on by default, so the board shows 5-hour and weekly limits when you use Claude from the desktop app or an IDE. Set `[claude] live_limits = false` to turn them off.
- `deskhub-setup ai` (was `claude`) asks which agent you use first, then only that agent's questions. `claude`, `codex` and `antigravity` still work as topics.
- Config names are now consistent: the Home widget `ai` (was `claude`), `internet` for the page, widget and section, `screen_off` for the sleep and night styles, `[[shortcuts]]` (was `[[tiles]]`), `[media]` with `[[media.servers]]`, and printer types `bambu_lan`, `bambu_cloud` and `snapmaker_sacp`. The old names keep working, so existing `config.toml` files need no changes.
- With `[internet] enabled = false`, the companion stops its background network checks.
- The idle screen timeout moved to the settings page's Screen and night tab.
- More settings apply without a restart (AI agent, alert delay, calendar days, Internet); the page says when a change needs one.

### Fixed

- `deskhub-flash` finds `config.toml` in the current folder.
- The release build runs the Claude Code bridge scripts when they aren't next to it.
- Removing a printer also removes its saved password under its old type name.
- Adding the Internet page or widget from the settings page starts its checks right away instead of showing nothing.
- Night hours and the screen timeout are range-checked on the board.

## [0.1.0] - 2026-11-30

First release.

### Added

- Windows installer (`DeskHub-0.1.0-setup.exe`): installs for your user without an admin prompt, adds Start menu entries and can start the companion with Windows. Settings live in `%APPDATA%\DeskHub` and are kept if you uninstall.
- Portable zip (`DeskHub-0.1.0-portable.zip`): unzip anywhere and run `deskhub.exe --tray`. Settings stay in that folder.
- `deskhub-cli.exe` runs the setup, settings page, calendars, printers, games and start-with-Windows tools without Python installed.
- Pages: Home, PC stats with an Internet view, AI (Claude Code and Codex limits), Calendar, Weather, Media (with Plex and Jellyfin), Shortcuts, 3D printer, Games, Timer and GitHub.
- Waiting alerts when a Claude Code session needs a permission or a reply.
- Settings page in the browser for Home layout, pages, shortcuts, calendars, printers, games, night mode and firmware.
- Firmware updates over Wi-Fi that install only after you tap the board.

### Notes

- Building and flashing firmware still needs this repo and ESP-IDF; the release builds show the board's firmware settings as unavailable.
