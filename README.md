# Ops Grid

**A lightweight, dual-machine LAN telemetry kiosk, focus suite, and standby clock built to repurpose an older Linux laptop into an always-on desk command center.**

![Ops Grid Dashboard](docs/screenshots/dashboard.png)

---

## Why This Was Built

I had an older **ASUS Zenbook (Intel Core i3-4030U, 4 GB RAM, 1366×768)** sitting on my desk alongside my primary **Mac mini**. Instead of letting it collect dust—or running heavy Electron/Grafana stacks that would peg an older dual-core CPU—I built **Ops Grid**:

- **Zero-bloat architecture**: Pure Python standard-library HTTP servers (`server.py` + `mac_stats.py`) and dependency-free HTML5 Canvas/SVG frontends.
- **Software-rendering friendly**: Tuned specifically for `--disable-gpu` / SwiftShader kiosks (throttled `requestAnimationFrame`, zero `shadowBlur`, cached telemetry) so it looks sharp without overheating the laptop.
- **More than a monitor**: A one-click macOS Dock launcher (`Ops Grid.app`) lets me switch the Zenbook display between **Live Telemetry**, a **Focus / Productivity Suite**, a **Standby Clock** with an analog-style tick, or toggle **Keep Awake** without touching the laptop.

---

## Screenshots

### Focus & Productivity Suite (`assets/productivity.html`)
Pomodoro & Deep Work timer, priority task queue with Pomodoro estimates, daily habits, timebox planner, 7-day analytics, scratchpad, synthesized Web Audio soundscapes (brown noise, soft rain, 40Hz gamma, 10Hz alpha), stopwatch with laps, box breathing, and Zen Mode.

![Ops Grid Productivity Suite](docs/screenshots/productivity.png)

### Standby Clock (`assets/screensaver.html`)
High-contrast `1366×768` standby clock with burn-in drift, a synthesized single-impulse mechanical tick per second, and an auto-hiding tick + system volume bar.

![Ops Grid Standby Clock](docs/screenshots/standby.png)

---

## Architecture

```text
┌─────────────────────────────┐         LAN (HTTP)         ┌─────────────────────────────┐
│  Mac mini (mac_stats.py)    │ ◄────────────────────────  │  Zenbook Kiosk (server.py)  │
│  • Port 8001 (read-only)    │    GET /stats.json         │  • Port 8000 (UI + API)     │
│  • nice 15, 3s JSON cache   │                            │  • sysfs brightness/volume  │
│  • sysctl / vm_stat / ps    │                            │  • In-tab /kiosk/go router  │
└─────────────────────────────┘                            └─────────────────────────────┘
              ▲                                                          ▲
              │                Ops Grid.app / .command                   │
              └─────────────────── SSH + HTTP control ───────────────────┘
```

- **[`server.py`](server.py)**: Zenbook telemetry, hardware control (`/setbrightness`, `/setvolume_local`, `/togglemute`), in-tab kiosk routing (`/kiosk/target`, `/kiosk/go`), and strict static file allowlisting.
- **[`mac_stats.py`](mac_stats.py)**: Ultra-lightweight macOS telemetry endpoint (`0.1%` CPU, ~23 MB RAM) with startup hardware caching and `3s` response caching.
- **[`index.html`](index.html)**: Asymmetric `12×3` Ops Grid UI with per-device colors (dark orange for Zenbook, white for Mac mini), independent auto-scaled CPU + Memory dual shaded-area graphs, 3D node orbs, 3D isometric link map, modal inspector (`Zenbook`, `Mac mini`, `Rings & Procs`, `Logs`), and an embedded crimson **J.A.R.V.I.S. Eye** ([`assets/eye.html`](assets/eye.html)) synced to fleet load.
- **[`assets/productivity.html`](assets/productivity.html)**: Full-screen focus, task, timeboxing, and soundscape workspace.
- **[`assets/screensaver.html`](assets/screensaver.html)**: Minimalist standby clock with Web Audio tick and auto-hiding volume bar.
- **[`assets/hud.html`](assets/hud.html)**: Tactical cockpit overlay view.
- **[`Start Zenbook Dashboard.command`](Start%20Zenbook%20Dashboard.command)**: Cross-machine launcher for starting/stopping services, switching Zenbook modes, and toggling `systemd-inhibit` Keep Awake.

---

## Security & Privacy Design

- **No hardcoded credentials or LAN IPs**: Local hostnames, LAN IPs, SSH usernames, and passwords live exclusively in gitignored `.env` and `config.json` files (see [`.env.example`](.env.example) and [`config.example.json`](config.example.json)).
- **LAN-only hardware controls**: Mutating endpoints (`/setbrightness`, `/setvolume_local`, `/togglemute`, `/kiosk/go`) verify private LAN / localhost client IPs and omit wildcard CORS headers.
- **Static file allowlist**: `server.py` serves only explicitly allowlisted HTML pages (`/` and `assets/*.html`), blocking access to source files, configs, and logs (`404`).
- **Hardened HTTP headers**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`.

---

## Quick Setup

1. **Clone & configure**:
   ```bash
   git clone https://github.com/Royson-salis-18/ops-grid.git
   cd ops-grid
   cp .env.example .env
   cp config.example.json config.json
   ```
   Edit `.env` (SSH host/user/paths) and `config.json` (your LAN IPs and device labels). Use SSH keys (recommended) or `ZENBOOK_PASS` in `.env`.

2. **Deploy to the Linux kiosk host**:
   Copy `server.py`, `config.json`, `index.html`, and `assets/` to your Linux machine's dashboard directory.

3. **Launch**:
   - On macOS, run `./"Start Zenbook Dashboard.command" --start` (or `--productivity`, `--stop`, `--awake-on`, `--awake-off`).
   - Open `http://<zenbook-ip>:8000/` on the kiosk display.
