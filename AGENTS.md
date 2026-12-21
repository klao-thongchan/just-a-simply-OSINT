# AGENTS.md

## Purpose

sOSINT is a quiet, read-only, high-density Bangkok OSINT watchboard for an always-on secondary IPS display in Warp on macOS (sized for fullscreen 1800×1169 and narrower terminals). Keep it calm and useful at a glance — not an attention feed, not flashy, and not a service that manages the Mac.

## Requirements to preserve

- **Display (IPS low-brightness):** Ultra-low-brightness dim palette on true black (`#000000` / xterm color `16`), with even dimmer sparkline block characters (`spark` style). Default `--brightness low`, with `ultra` (dark room) and `normal` presets. No blinking, animation, tickers, or scrolling. Show Bangkok time (`ICT`) to the minute (plus `UTC`, `TYO`, `NYC` when space permits).
- **Fullscreen density:** Dynamically fill available terminal height and width across the 6-panel 2×3 grid with real, aligned data (no dead voids, no truncated numeric columns like `[HN]` counts). Fall back cleanly to a single column on narrow/short terminals.
- **Efficiency (CPU/GPU/Power):** Keep idle resource usage near zero. Use an event-driven `select()` + self-pipe main loop sleeping to minute boundaries (no sub-second polling loops). Redraw only when content changes (`noutrefresh()` + `doupdate()`). Run no idle background threads, and cache slow-changing annual data (World Bank macro indicators) in memory for 6 hours. Refresh live feeds every 15 minutes by default; slow data sources must never block keyboard input.
- **Shell & commands:** Keep `sOSINT` as the entry point, including when run via a symlink on PATH. In the fullscreen view, `/exit` and `/quit` followed by Enter must restore the terminal and return to the shell; `/refresh` triggers an immediate refresh (bypassing TTL caches); `/next` rotates Obsidian resurfaced note, On This Day items, and reference cards. Keep `--once` usable without an interactive terminal; see [README.md](README.md) for supported flags (`--station`, `--interval`, `--vault`, `--no-vault`, `--brightness`).
- **Panels (read-only):**
  1. **Air & Env:** Prefer Air4Thai station PM2.5 (plus nearby Bangkok stations when live). Label the Open-Meteo/CAMS fallback and 24h past/forecast trends as model estimates, not station measurements. Show source, ICT reading time, µg/m³, current Bangkok weather, sunrise/sunset, and 3-day forecast. Keep the last valid reading in memory and mark it `STALE` on refresh failure or age > 3h; report `Unavailable` when no prior reading exists.
  2. **Obsidian Vault:** Strictly read-only (auto-discover open vault or `--vault` / `--no-vault`). Show note count, 7d activity sparkline, 7d/30d counts, top folders, open checkboxes (when present), resurfaced note with inline metadata stripped, and recent notes.
  3. **Data & Statistics:** Frankfurter ECB FX vs THB (10 currencies, 10d change, sparklines) and World Bank Thailand macro table (cached 6h in memory).
  4. **World Research Pulse:** Wikipedia most-read (excluding main/special pages) and Hacker News top stories with unclipped scores and comment counts.
  5. **Network, Egress & Local Node:** Egress IP/ASN/org (`api.ip.sb` with `ipinfo.io` fallback), local interface/IP/gateway/DNS/VPN status, passive TCP connect timing (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`), TCP socket counts/ports, host load/uptime/memory/disk/power/OS, and **Hermes** (`ai.hermes.gateway` local `launchctl` state only — never proves remote/model reachability; never message, start, or restart Hermes).
  6. **Knowledge & Reference:** Wikipedia Today's Featured Article, rotating On This Day events, and curated IT/networking/OSINT reference cards.
- **Scope & safety:** Keep Python standard-library-only. Use public read-only feeds with TLS verification enabled and bounded timeouts/payloads. No accounts, API keys, AI calls, or persistent data by default. Do not add autostart or change macOS power, display, or shell settings without an explicit request.

## Check behavior changes

- **Launcher, UI, or power:** Run the actual launcher (`./sOSINT` if not on PATH). In two separate PTY sessions at fullscreen size (e.g., `60×210`), test `/exit` and `/quit` and confirm clean exit code `0`, alternate-screen exit, and cursor restore. Confirm responsiveness during refresh, zero line width overflow, and minimal idle CPU usage (no sub-second polling).
- **Feeds or status:** Run `python3 -m unittest discover -s tests -v` with offline fixtures covering Air4Thai station success, model fallback label, both feeds failing after a valid read (`STALE`), no reading at startup (`Unavailable`), Obsidian metadata stripping, unclipped `[HN]` counts, FX/weather parsers, and brightness palettes. Run `./sOSINT --once` to verify live output; distinguish upstream availability from fixture results. Verify that the Hermes label says `local service only`.
