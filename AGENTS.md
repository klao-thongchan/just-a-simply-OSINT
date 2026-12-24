# AGENTS.md

## Purpose

sOSINT is a quiet, read-only, high-density Bangkok OSINT watchboard for an always-on secondary IPS display in Warp on macOS (sized for fullscreen 1800×1169 and narrower terminals). Keep it calm and useful at a glance — not an attention feed, not flashy, and not a service that manages the Mac.

## Design & domain judgment

- **Display aesthetics:** Keep a low-brightness dim palette on true black (`#000000` / xterm `16`) with dimmer `spark` sparklines, `low`/`ultra`/`normal` presets, Bangkok `ICT` clock (plus `UTC`/`TYO`/`NYC` when space permits), and a calm 3-row × 2-column fullscreen grid with a clean single-column fallback.
- **Honest labeling:** Prefer Air4Thai station PM2.5; always label Open-Meteo/CAMS fallback and trends as model estimates, not station measurements. Preserve the last valid reading in memory and mark it `STALE` on refresh failure or age > 3h (`Unavailable` when none exists). Hermes is local `launchctl` state only (`local service only`) — never implies remote/model reachability. Obsidian vault access is strictly read-only.
- **Fixture and screenshot privacy:** Use synthetic-only input for committed tests, demos, and README previews (RFC 5737 IPv4, RFC 3849 IPv6, private-use ASNs, generic vault/host/provider labels). Public probe destinations may be named. Never include live network identifiers, host details, vault contents, or credentials; inspect and sanitize before committing or sharing.
- **Scope & safety:** Use public, keyless, read-only feeds only — no accounts, API keys, AI calls, or persistent data by default. Keep `sOSINT` runnable via a symlink on `PATH` and `--once` usable non-interactively. Do not add autostart or modify macOS power, display, or shell settings without an explicit request.

## Verification

- Run `./verify` after every change (enforces `tools/check.py` static rules, unit tests, 24 synthetic golden frames, and `./sOSINT` PTY `/exit`/`/quit`/resize/idle-CPU checks).
- Use `python3 tools/drive.py frame|pty|check-golden|update-golden|map` for offline inspection and updating golden frames when layout changes are intentional.
- Run `./sOSINT --once` only to check live upstream availability (distinguish upstream outages from local regressions).
