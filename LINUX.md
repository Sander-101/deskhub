# Desk Hub on Linux

The firmware is the same on any OS. This page covers the companion on a Linux desktop
(written for Arch/CachyOS with KDE Plasma and PipeWire; other distributions differ
only in package names). Everything in the [README](README.md) applies unless it says
otherwise here.

## What works how

| Feature | On Linux |
| --- | --- |
| PC stats | `psutil`; CPU name from `/proc/cpuinfo`; NVIDIA GPU through NVML (the proprietary or open NVIDIA driver). Disk is `/`. |
| Media | **MPRIS** over D-Bus: Spotify, Firefox/Chromium (YouTube), VLC, mpv… Title, artist, cover, seek bar and buttons. To hide a player (e.g. a Twitch stream in Firefox), add `ignore = ["firefox", "plasma-browser-integration"]` under `[media]` in `config.toml`. |
| PC sleeps → board sleeps | The board goes dark when the screen **locks** (`org.freedesktop.ScreenSaver`) or the PC **suspends** (logind). Plain monitor power-off (DPMS) without a lock isn't seen. |
| Shortcut tiles | Keys through **ydotool** (Wayland and X11) or **xdotool** (X11); `open` through `xdg-open`; volume through `wpctl` (or `pactl`); lock through `loginctl lock-session`. |
| Mic / speaker mute tiles | `wpctl` (PipeWire), falling back to `pactl` (PulseAudio). |
| Steam | `~/.steam` (native or Flatpak): recent games, covers, playtime. The running game comes from `~/.steam/registry.vdf` or Steam's `reaper` launcher. |
| Games that aren't on Steam | Match on the **Linux** process name (`java`, not `javaw.exe`). Window-title matching is Windows-only. |
| Claude Code usage and alerts | Same as Windows. *Show on PC* can't bring a window to the front (Wayland doesn't allow it). |
| Start with your desktop | A systemd **user** service instead of a Startup shortcut. |
| Tray icon | Not on Linux. Open the settings page with `uv run deskhub-config`. |
| One companion at a time | An `flock` on `~/.deskhub/companion.lock`: a second one (say, in a terminal while the service runs) exits with a message. |

## 1. Install the tools

Arch / CachyOS:

```bash
sudo pacman -S --needed git cmake ninja python ccache dfu-util libusb flex bison gperf gcc make uv
```

Optional, for shortcut tiles: `ydotool` (keys on Wayland) or `xdotool` (X11). `wpctl`
comes with PipeWire, `xdg-open` with `xdg-utils`.

ESP-IDF 5.5:

```bash
mkdir -p ~/esp && git clone -b v5.5.1 --recursive --depth 1 --shallow-submodules https://github.com/espressif/esp-idf.git ~/esp/esp-idf && ~/esp/esp-idf/install.sh esp32s3
```

Setup and `deskhub-flash` find it in `~/esp/esp-idf*` or `IDF_PATH`.

Let yourself use the board's USB port (`/dev/ttyACM0`): the group is `uucp` on Arch,
`dialout` on Debian/Ubuntu. It takes effect at your next login (or reboot); `newgrp uucp`
gives it to one shell right away.

```bash
sudo usermod -aG uucp $USER
```

## 2. First flash

The board's factory demo can hold the USB pins, so the PC may not see it at all. Unplug
it, **hold BOOT, plug it in, release BOOT**, and it shows up as `/dev/ttyACM0`. A cable
that only charges also shows nothing: `sudo dmesg -W` while plugging in should print
`idVendor=303a`.

Then run setup as in the README (`uv run deskhub-setup`), or by hand:

```bash
cd firmware && . ~/esp/esp-idf/export.sh && idf.py menuconfig && idf.py -p /dev/ttyACM0 build flash monitor
```

After a flash from download mode the board may wait in download mode again: press **RESET**.
Later updates go over Wi-Fi (`uv run deskhub-flash`), no BOOT button needed.

## 3. The companion

```bash
cd companion && uv sync && cp config.example.toml config.toml
```

Put the board's token in `[hub] token`. If `deskhub.local` doesn't resolve (`getent hosts deskhub.local`
prints nothing; needs `nss-mdns` and Avahi, and a firewall that lets mDNS in), use the board's IP:

```toml
[hub]
host = "192.168.1.224"
token = "..."
```

The board prints its IP in `idf.py monitor` (`net: connected, ip ...`). Give it a fixed lease in your router.

Run it in a terminal first:

```bash
uv run python -m deskhub --verbose
```

### Start with your desktop

```bash
uv run deskhub-install && systemctl --user start deskhub-companion
```

This writes `~/.config/systemd/user/deskhub-companion.service`, tied to
`graphical-session.target`. Its log: `journalctl --user -u deskhub-companion -f`.
`uv run deskhub-install --remove` takes it away.

### Key shortcut tiles on Wayland

ydotool types through the kernel's uinput device, so it works on any desktop, but its
service must run:

```bash
sudo pacman -S ydotool && systemctl --user enable --now ydotool
```

If `ydotool` reports a permission problem on `/dev/uinput`, add yourself to the `input` group
(or follow your distribution's ydotool notes) and log in again.
