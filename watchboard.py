#!/usr/bin/env python3
"""A quiet, read-only Bangkok OSINT watchboard."""
from __future__ import annotations

import argparse
import curses
from datetime import datetime, timedelta
import os
import queue
import re
import select
import signal
import sys
import threading
import time

from feeds import (
    BKK,
    ObsidianSummary,
    Reading,
    check_host_local,
    check_network_local,
    clean_text,
    discover_obsidian_vault,
    fetch_air,
    fetch_air_with_stations,
    fetch_egress,
    fetch_fx,
    fetch_hn_top,
    fetch_weather_and_trend,
    fetch_wikipedia_featured,
    fetch_worldbank_all,
    gateway_status,
    is_old,
    measurement,
    model_reading,
    scan_obsidian_vault,
    station_reading,
)
from layout import (
    PanelState,
    WatchboardState,
    render_grid,
    render_plain,
)


def _load_version() -> str:
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "VERSION")
    try:
        with open(path, encoding="utf-8") as handle:
            value = handle.read().strip()
            return value if value else "0.0.0-dev"
    except OSError:
        return "0.0.0-dev"


VERSION = _load_version()
QUIT = {"/exit", "/quit"}
REFRESH = {"/refresh"}
NEXT = {"/next"}
MACRO_CACHE_TTL = timedelta(hours=6)

# IPS-friendly palettes on true black (xterm color 16 = #000000), all rendered with A_DIM.
BRIGHTNESS_PALETTES = {
    "low": {
        "bg": 16,
        "dim": 240,
        "border": 234,
        "title": 60,
        "ok": 65,
        "warn": 94,
        "muted": 237,
        "spark": 238,
    },
    "ultra": {
        "bg": 16,
        "dim": 238,
        "border": 233,
        "title": 239,
        "ok": 22,
        "warn": 94,
        "muted": 236,
        "spark": 236,
    },
    "normal": {
        "bg": 16,
        "dim": 244,
        "border": 237,
        "title": 109,
        "ok": 108,
        "warn": 136,
        "muted": 240,
        "spark": 240,
    },
}


def safe_label(value: object) -> str:
    return clean_text(value)


def source_check(station_id: str) -> Reading | None:
    return fetch_air(station_id, version=VERSION)


def board(reading, failed, hermes, hermes_checked, now):
    """Legacy single-block formatter preserved for compatibility."""
    lines = [f"sOSINT v{VERSION}   /   BANGKOK", now.strftime("%a %d %b  %H:%M") + " ICT", ""]
    if reading:
        tag = " · STALE" if failed or is_old(reading, now) else ""
        lines += [
            f"PM2.5    {reading.value:g} µg/m³{tag}",
            f"         {safe_label(reading.source)}",
            f"         Reading {reading.timestamp:%d %b %H:%M} ICT",
        ]
    else:
        lines += ["PM2.5    " + ("Unavailable" if failed else "Checking…"), "", ""]
    lines += ["", f"HERMES   {hermes}"]
    if hermes_checked:
        lines.append(f"         Checked {hermes_checked:%H:%M} ICT · local service only")
    return lines


def _resolve_vault(args) -> tuple[str | None, bool]:
    if args.no_vault:
        return (None, True)
    if args.vault:
        return (os.path.expanduser(args.vault), False)
    return (discover_obsidian_vault(), False)


def _obsidian_job(vault_path: str | None, disabled: bool, cycle: int) -> ObsidianSummary:
    if disabled:
        return ObsidianSummary("", "", 0, (0,) * 7, (), (), "", "", "", status="disabled")
    return scan_obsidian_vault(vault_path, cycle=cycle)


def _panel_jobs(
    args,
    vault_path: str | None,
    vault_disabled: bool,
    cycle: int,
    include_macro: bool = True,
) -> dict[str, object]:
    jobs: dict[str, object] = {
        "hermes": gateway_status,
        "host": check_host_local,
        "net_local": check_network_local,
        "obsidian": lambda: _obsidian_job(vault_path, vault_disabled, cycle),
        "air": lambda: fetch_air_with_stations(args.station, version=VERSION),
        "weather": lambda: fetch_weather_and_trend(version=VERSION),
        "fx": lambda: fetch_fx(version=VERSION),
        "wiki": lambda: fetch_wikipedia_featured(version=VERSION),
        "hn": lambda: fetch_hn_top(version=VERSION, limit=10),
        "egress": lambda: fetch_egress(version=VERSION),
    }
    if include_macro:
        jobs["macro"] = lambda: fetch_worldbank_all(version=VERSION)
    return jobs


def _apply_result(state: WatchboardState, key: str, result: object, stamp: datetime) -> None:
    panel: PanelState = getattr(state, key)
    panel.checking = False
    panel.updated_at = stamp
    if key == "hermes":
        panel.data = result
        panel.failed = result == "Local gateway status unavailable"
    elif key == "obsidian":
        panel.data = result
        panel.failed = False
    elif key == "air":
        if isinstance(result, tuple) and len(result) == 2:
            reading, stations = result
            if reading is None:
                panel.failed = True
            else:
                panel.data = reading
                panel.failed = False
                state.air_stations = tuple(stations) if stations else ()
        elif result is None:
            panel.failed = True
        else:
            panel.data = result
            panel.failed = False
    elif result is None:
        panel.failed = True
    else:
        panel.data = result
        panel.failed = False


def _wake(wake_fd: int | None) -> None:
    if wake_fd is None:
        return
    try:
        os.write(wake_fd, b"\x01")
    except OSError:
        pass


def _spawn_job(key: str, fn, output: queue.SimpleQueue, wake_fd: int | None = None) -> None:
    def runner():
        try:
            result = fn()
        except Exception:
            result = None
        output.put((key, result, datetime.now(BKK)))
        _wake(wake_fd)

    threading.Thread(target=runner, daemon=True).start()


def _init_styles(screen, brightness: str = "low") -> dict[str, int]:
    dim = curses.A_DIM
    palette = BRIGHTNESS_PALETTES.get(brightness, BRIGHTNESS_PALETTES["low"])
    styles = {k: dim for k in ("dim", "border", "title", "ok", "warn", "muted", "spark")}
    if curses.has_colors():
        curses.start_color()
        if curses.COLORS >= 256:
            bg = palette["bg"]
            curses.init_pair(1, palette["dim"], bg)
            curses.init_pair(2, palette["border"], bg)
            curses.init_pair(3, palette["title"], bg)
            curses.init_pair(4, palette["ok"], bg)
            curses.init_pair(5, palette["warn"], bg)
            curses.init_pair(6, palette["muted"], bg)
            curses.init_pair(7, palette["spark"], bg)
        else:
            curses.init_pair(1, curses.COLOR_WHITE, curses.COLOR_BLACK)
            curses.init_pair(2, curses.COLOR_WHITE, curses.COLOR_BLACK)
            curses.init_pair(3, curses.COLOR_CYAN, curses.COLOR_BLACK)
            curses.init_pair(4, curses.COLOR_GREEN, curses.COLOR_BLACK)
            curses.init_pair(5, curses.COLOR_YELLOW, curses.COLOR_BLACK)
            curses.init_pair(6, curses.COLOR_WHITE, curses.COLOR_BLACK)
            curses.init_pair(7, curses.COLOR_WHITE, curses.COLOR_BLACK)
        styles = {
            "dim": dim | curses.color_pair(1),
            "border": dim | curses.color_pair(2),
            "title": dim | curses.color_pair(3),
            "ok": dim | curses.color_pair(4),
            "warn": dim | curses.color_pair(5),
            "muted": dim | curses.color_pair(6),
            "spark": dim | curses.color_pair(7),
        }
        screen.bkgd(" ", dim | curses.color_pair(1))
    return styles


def _macro_cache_fresh(state: WatchboardState, now_dt: datetime) -> bool:
    panel = state.macro
    return (
        panel.data is not None
        and not panel.failed
        and panel.updated_at is not None
        and (now_dt - panel.updated_at) < MACRO_CACHE_TTL
    )


def fullscreen(screen, args) -> None:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    brightness = getattr(args, "brightness", "low")
    styles = _init_styles(screen, brightness=brightness)
    screen.nodelay(True)

    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)
    stdin_fd = sys.stdin.fileno()

    need_resize = False
    prev_winch = signal.getsignal(signal.SIGWINCH)

    def _on_winch(_signum, _frame):
        nonlocal need_resize
        need_resize = True
        _wake(wake_w)

    signal.signal(signal.SIGWINCH, _on_winch)

    vault_path, vault_disabled = _resolve_vault(args)
    output: queue.SimpleQueue = queue.SimpleQueue()
    state = WatchboardState(
        version=VERSION,
        station_id=args.station,
        now=datetime.now(BKK),
    )

    due = 0.0
    pending: set[str] = set()
    command = ""
    last_frame = None
    last_minute = None
    dirty = True

    def start_full_refresh(force: bool = False):
        nonlocal due, dirty
        now_dt = datetime.now(BKK)
        include_macro = force or not _macro_cache_fresh(state, now_dt)
        jobs = _panel_jobs(args, vault_path, vault_disabled, state.cycle, include_macro=include_macro)
        state.syncing = True
        for key, fn in jobs.items():
            if key in pending:
                continue
            pending.add(key)
            getattr(state, key).checking = True
            _spawn_job(key, fn, output, wake_fd=wake_w)
        due = time.monotonic() + args.interval * 60
        state.next_sync = now_dt + timedelta(minutes=args.interval)
        dirty = True

    try:
        while True:
            if need_resize:
                need_resize = False
                try:
                    ts = os.get_terminal_size()
                    curses.resizeterm(ts.lines, ts.columns)
                    screen.clearok(True)
                except (OSError, curses.error):
                    pass
                last_frame = None
                dirty = True

            now_mono = time.monotonic()
            if not pending and now_mono >= due:
                start_full_refresh(force=False)

            while not output.empty():
                key, result, stamp = output.get_nowait()
                pending.discard(key)
                _apply_result(state, key, result, stamp)
                if not pending:
                    state.syncing = False
                dirty = True

            now_dt = datetime.now(BKK)
            cur_minute = (now_dt.year, now_dt.month, now_dt.day, now_dt.hour, now_dt.minute)
            if cur_minute != last_minute:
                last_minute = cur_minute
                dirty = True

            if dirty:
                state.now = now_dt
                rows, cols = screen.getmaxyx()
                styled_lines = render_grid(state, rows, cols, command=command)
                frame = (rows, cols, tuple(tuple(line) for line in styled_lines))
                if frame != last_frame:
                    screen.erase()
                    for r_idx, spans in enumerate(styled_lines[:rows]):
                        try:
                            screen.move(r_idx, 0)
                            for text, style_key in spans:
                                if text:
                                    screen.addstr(text, styles.get(style_key, styles["dim"]))
                        except curses.error:
                            pass
                    screen.noutrefresh()
                    curses.doupdate()
                    last_frame = frame
                dirty = False

            # Sleep completely until input, worker completion, resize, next minute tick, or refresh due.
            secs_to_minute = 60.0 - (now_dt.second + now_dt.microsecond / 1_000_000.0) + 0.05
            wait_secs = max(0.05, secs_to_minute)
            if not pending:
                until_due = due - time.monotonic()
                wait_secs = 0.0 if until_due <= 0 else min(wait_secs, until_due)

            try:
                ready, _, _ = select.select([stdin_fd, wake_r], [], [], wait_secs)
            except InterruptedError:
                continue

            if wake_r in ready:
                try:
                    while os.read(wake_r, 4096):
                        pass
                except OSError:
                    pass

            if stdin_fd in ready:
                while True:
                    try:
                        key = screen.get_wch()
                    except curses.error:
                        break
                    if key in ("\r", "\n", curses.KEY_ENTER):
                        cmd = command.strip().lower()
                        command = ""
                        dirty = True
                        if cmd in QUIT:
                            return
                        if cmd in REFRESH:
                            start_full_refresh(force=True)
                        elif cmd in NEXT:
                            state.cycle += 1
                            if "obsidian" not in pending:
                                pending.add("obsidian")
                                _spawn_job(
                                    "obsidian",
                                    lambda c=state.cycle: _obsidian_job(vault_path, vault_disabled, c),
                                    output,
                                    wake_fd=wake_w,
                                )
                            if state.macro.data is None and "macro" not in pending:
                                pending.add("macro")
                                state.macro.checking = True
                                _spawn_job(
                                    "macro",
                                    lambda: fetch_worldbank_all(version=VERSION),
                                    output,
                                    wake_fd=wake_w,
                                )
                                state.syncing = True
                    elif key == "\x04":
                        return
                    elif key in ("\x7f", "\b", curses.KEY_BACKSPACE):
                        if command:
                            command = command[:-1]
                            dirty = True
                    elif isinstance(key, str) and key.isprintable() and len(command) < 48:
                        command += key
                        dirty = True
                    elif key == curses.KEY_RESIZE:
                        last_frame = None
                        dirty = True
    finally:
        signal.signal(signal.SIGWINCH, prev_winch)
        for fd in (wake_r, wake_w):
            try:
                os.close(fd)
            except OSError:
                pass


def run_once(args) -> str:
    vault_path, vault_disabled = _resolve_vault(args)
    output: queue.SimpleQueue = queue.SimpleQueue()
    state = WatchboardState(
        version=VERSION,
        station_id=args.station,
        now=datetime.now(BKK),
    )
    jobs = _panel_jobs(args, vault_path, vault_disabled, cycle=0, include_macro=True)
    for key, fn in jobs.items():
        def runner(k=key, f=fn):
            try:
                res = f()
            except Exception:
                res = None
            output.put((k, res, datetime.now(BKK)))

        threading.Thread(target=runner, daemon=True).start()

    remaining = len(jobs)
    deadline = time.monotonic() + 12.0
    while remaining > 0:
        timeout = max(0.05, deadline - time.monotonic())
        if time.monotonic() >= deadline:
            break
        try:
            key, result, stamp = output.get(timeout=timeout)
        except queue.Empty:
            break
        _apply_result(state, key, result, stamp)
        remaining -= 1

    state.now = datetime.now(BKK)
    return render_plain(state)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-V", "--version", action="version", version=f"sOSINT {VERSION}")
    parser.add_argument("--station", default="50t", help="Air4Thai station ID (default: 50t)")
    parser.add_argument("--interval", type=int, default=15, metavar="MINUTES")
    parser.add_argument("--once", action="store_true", help="Print one live check and return")
    parser.add_argument("--vault", default=None, help="Read-only Obsidian vault directory")
    parser.add_argument("--no-vault", action="store_true", help="Disable Obsidian vault reading")
    parser.add_argument(
        "--brightness",
        choices=("low", "ultra", "normal"),
        default="low",
        help="IPS display brightness preset (default: low)",
    )
    args = parser.parse_args()
    if not 1 <= args.interval <= 1440:
        parser.error("--interval must be 1–1440 minutes")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", args.station):
        parser.error("invalid Air4Thai station ID")
    if args.once:
        print(run_once(args))
        return
    if not (os.isatty(0) and os.isatty(1)):
        parser.error("interactive terminal required; use --once for plain output")
    try:
        curses.wrapper(fullscreen, args)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
