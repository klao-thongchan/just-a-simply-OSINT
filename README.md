# just-a-simply-OSINT v0.5.0

![Version](https://img.shields.io/badge/version-0.5.0-informational)

A quiet, read-only, IPS-friendly Bangkok terminal watchboard — no Python dependencies, API keys, accounts, or AI calls.


## Dashboard previews

**Fullscreen layout (normal brightness)**

![sOSINT fullscreen dashboard with illustrative data and hidden network identifiers](docs/screenshots/dashboard-normal.png)

<details>
<summary>Low brightness preview</summary>

![sOSINT fullscreen dashboard in its low-brightness palette](docs/screenshots/dashboard-low.png)

</details>

Both 1800 × 1169 previews are rendered from the actual dashboard layout using offline synthetic fixtures, not captured from a live system. The only numerical IP addresses shown are the app's fixed public probe destinations (Cloudflare, Google and Quad9). Public/local egress addresses, gateways, DNS settings, listening ports, provider identifiers, host details and Obsidian content are hidden or synthetic.

**Privacy note:** The live board can display network and vault details; do not publish raw screenshots without first removing sensitive information.

## What It Displays

A responsive, high-density 6-panel grid (sized for fullscreen Warp on macOS, including 1800×1169 displays, with a compact single-column fallback for narrow terminals) on a true-black background with dimmed colors tuned for secondary IPS monitors:

- **Bangkok Air & Env** — PM2.5 from [Air4Thai](https://air4thai.pcd.go.th/) station readings when available (plus nearby Bangkok stations), with [Open-Meteo Air Quality](https://open-meteo.com/en/docs/air-quality-api) (Copernicus CAMS Global) as a clearly labeled fallback model estimate. Includes 24h past and forecast CAMS PM2.5 sparklines, CAMS pollutant summary (`US AQI`, `PM10`, `O₃`, `NO₂`), current weather (feels-like, RH, wind, pressure, cloud, UV, sunrise/sunset ICT), and a 3-day Bangkok forecast. Readings are marked `STALE` if older than 3 hours or if later refreshes fail.
- **Obsidian Vault (read-only)** — Auto-discovers your open Obsidian vault from `~/Library/Application Support/obsidian/obsidian.json` (or pass `--vault <PATH>` / `--no-vault`). Shows note count, 7-day editing sparkline, 7d/30d modified counts, top folders, open `- [ ]` tasks, a resurfaced note excerpt (inline metadata stripped), and recent notes. Never modifies vault files.
- **Data & Statistics** — 10 THB exchange rates (`USD`, `EUR`, `GBP`, `SGD`, `AUD`, `CHF`, `100 JPY`, `1000 KRW`, `CNY`, `MYR`) with 10-day % change and sparklines from [Frankfurter](https://www.frankfurter.app/) (ECB data), plus a 6-row Thailand macro table from the [World Bank Open Data API](https://datahelpdesk.worldbank.org/knowledgebase/articles/889392) (cached in memory for 6 hours).
- **World Research Pulse** — Up to 12 most-read Wikipedia articles (excluding main/special pages) with view counts, alongside up to 10 top Hacker News stories with aligned scores and comment counts.
- **Network, Egress & Local Node** — Public egress IP/ASN/org (`api.ip.sb` with `ipinfo.io` fallback), local interface/IPv4/gateway/DNS/VPN status, passive TCP connect timing to `1.1.1.1`, `8.8.8.8`, and `9.9.9.9`, TCP socket counts and listening ports, host load/uptime/memory/disk/power/OS info, and **Hermes status** (local macOS `ai.hermes.gateway` `launchctl` service status only — does not check remote/model reachability or message Hermes).
- **Knowledge & Reference** — Wikipedia Today's Featured Article, rotating On This Day entries, and curated IT/networking/OSINT reference cards.

## Low CPU / GPU / Power Design

- Pure event-driven `select()` + self-pipe main loop sleeping to exact minute boundaries (no sub-second polling).
- Redraws only when frame content actually changes (`noutrefresh()` + `doupdate()`).
- In-memory 6-hour cache for slow-changing annual World Bank macro data.
- IPS-friendly true-black (`#000000`) background with dimmed text and even dimmer sparklines (`--brightness low|ultra|normal`).

## Requirements

- Python 3 (standard library only)
- A terminal with `curses` support (tested on macOS)

## Usage

Run from the repository directory:

```sh
./sOSINT
./sOSINT --brightness ultra
./sOSINT --once
./sOSINT --interval 20
./sOSINT --station 50t
./sOSINT --vault ~/Documents/MyVault
./sOSINT --no-vault
```

To run `sOSINT` from any shell, optionally symlink the launcher onto your `PATH`:

```sh
ln -s "$(pwd)/sOSINT" /usr/local/bin/sOSINT
```

Interactive commands (type and press Enter):

- `/exit` or `/quit` — restore the terminal and return to the shell (`Ctrl+C` / `Ctrl+D` also exit)
- `/refresh` — trigger an immediate full refresh (bypasses 6h macro cache)
- `/next` — rotate the resurfaced Obsidian note, On This Day entries, and reference cards
- `/hidden` (or `hidden`) — toggle `[hidden]` redaction of sensitive data (egress IP/ASN/org, local IP/gateway/DNS, listening ports, system info, and Obsidian vault names/notes/tasks) for safe screenshots
- `Tab` — cycle brightness preset live (`low` → `ultra` → `normal`)

On macOS, launching `./sOSINT` interactively automatically enters native fullscreen and restores the window on `/exit`, `/quit`, `Ctrl+C`, or `Ctrl+D` (requires macOS Accessibility permission for your terminal app; skipped for `--once`, SSH sessions, or if already fullscreen).

## Options

| Flag | Description | Default |
| --- | --- | --- |
| `-V`, `--version` | Show the current version and exit | — |
| `--station <ID>` | Air4Thai station ID | `50t` |
| `--interval <MINUTES>` | Refresh interval in minutes (`1`–`1440`) | `15` |
| `--brightness <PRESET>` | IPS display preset (`low`, `ultra`, `normal`) | `low` |
| `--once` | Print a single check and exit | — |
| `--vault <PATH>` | Read-only Obsidian vault directory | Auto-discover |
| `--no-vault` | Disable Obsidian vault reading | `False` |

## Tests

Run the offline fixture test suite:

```sh
python3 -m unittest discover -s tests -v
```

## Versioning

`VERSION` is the single source of truth for the CLI (`--version`), HTTP `User-Agent`, watchboard header, and this README:

```sh
./sOSINT --version          # print installed version
./bump-version              # show current version
./bump-version patch        # bump patch (also: minor, major, or X.Y.Z)
./bump-version patch --dry-run
./bump-version minor --tag  # bump, commit, and create annotated git tag
```

## Changelog

### v0.5.0 (2026-12-31)
- Added `/hidden` (or `hidden`) interactive command to toggle `[hidden]` redaction of sensitive network, host, and Obsidian vault data for safe screenshots.

### v0.4.0 (2026-12-29)
- Added automatic macOS native fullscreen on interactive launch and automatic restore on exit (`/exit`, `/quit`, `Ctrl+C`, `Ctrl+D`).
- Added `Tab` key to cycle IPS brightness presets live (`low` → `ultra` → `normal`).

### v0.2.0 (2026-12-21 – 2026-12-24)
- Expanded to a responsive 6-panel Bangkok OSINT watchboard with an event-driven `select()` + self-pipe loop for minimal idle CPU.
- Added `--brightness low|ultra|normal` presets, read-only Obsidian vault panel, ECB FX & World Bank macro stats, Wikipedia/Hacker News pulse, network/egress/host telemetry, and Knowledge & Reference cards.
- Added static AST checks (`tools/check.py`), offline synthetic fixtures, 24 golden frames, PTY lifecycle tests, `./verify`, and synthetic dashboard previews.

### v0.1.0 (2026-12-20 – 2026-12-21)
- Initial read-only Bangkok terminal watchboard (`sOSINT` launcher, Air4Thai PM2.5 with Open-Meteo/CAMS Global fallback, local macOS Hermes `launchctl` status, and `VERSION` / `bump-version` tooling).

## Notes

- Valid readings are kept in memory only; nothing is persisted by default.
- Does not change macOS power or display settings, keep the computer awake, install background jobs, or publish data (interactive macOS runs only toggle the terminal window's fullscreen state on launch and exit).
