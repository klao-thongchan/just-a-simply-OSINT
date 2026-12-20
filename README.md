# just-a-simply-OSINT

A quiet, read-only Bangkok terminal watchboard — no Python dependencies, API keys, accounts, or AI calls.

## What It Displays

- **Bangkok time (`ICT`)** — updated once per minute without scrolling.
- **PM2.5** — fetched from [Air4Thai](https://air4thai.pcd.go.th/) station readings when available, with [Open-Meteo Air Quality](https://open-meteo.com/en/docs/air-quality-api) (Copernicus CAMS Global) for central Bangkok as a clearly labeled fallback model estimate. Readings are marked `STALE` if older than 3 hours or if later refreshes fail.
- **Hermes status** — local macOS `ai.hermes.gateway` `launchctl` service status only. It does not check remote or model reachability and does not send messages to Hermes.

## Requirements

- Python 3 (standard library only)
- A terminal with `curses` support (tested on macOS)

## Usage

Run from the repository directory:

```sh
./sOSINT
./sOSINT --once
./sOSINT --interval 20
./sOSINT --station 50t
```

To run `sOSINT` from any shell, optionally symlink the launcher onto your `PATH`:

```sh
ln -s "$(pwd)/sOSINT" /usr/local/bin/sOSINT
```

To exit the fullscreen view, type `/exit` or `/quit` and press Enter (or press `Ctrl+C` / `Ctrl+D`).

## Options

| Flag | Description | Default |
| --- | --- | --- |
| `--station <ID>` | Air4Thai station ID | `50t` |
| `--interval <MINUTES>` | Refresh interval in minutes (`1`–`1440`) | `15` |
| `--once` | Print a single check and exit | — |

## Notes

- Valid readings are kept in memory only; nothing is persisted by default.
- Does not change macOS or display settings, keep the computer awake, install background jobs, or publish data.
