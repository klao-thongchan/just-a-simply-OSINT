#!/usr/bin/env python3
"""A quiet, read-only Bangkok OSINT watchboard."""
from __future__ import annotations

import argparse
import contextlib
import curses
from dataclasses import dataclass
from datetime import datetime, timedelta
import os
import queue
import re
import select
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from feeds import (
    BKK,
    VERSION,
    HermesStatus,
    ObsidianSummary,
    check_host_local,
    check_network_local,
    discover_obsidian_vault,
    fetch_air_with_stations,
    fetch_egress,
    fetch_fx,
    fetch_hn_top,
    fetch_weather_and_trend,
    fetch_wikipedia_featured,
    fetch_worldbank_all,
    gateway_status,
    scan_obsidian_vault,
)
from layout import (
    PanelState,
    WatchboardState,
    render_grid,
    render_plain,
)


QUIT = {"/exit", "/quit"}
REFRESH = {"/refresh"}
NEXT = {"/next"}
HIDDEN = {"/hidden", "hidden"}
MACRO_CACHE_TTL = timedelta(hours=6)
JOB_TIMEOUT_SECS = 30.0

# IPS-friendly palettes on true black (xterm color 16 = #000000), all rendered with A_DIM.
BRIGHTNESS_ORDER: tuple[str, ...] = ("low", "ultra", "normal")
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


def _fixture_scenario() -> str | None:
    return os.environ.get("SOSINT_FIXTURE", "").strip() or None


_MACOS_ENTER_FULLSCREEN_SCRIPT = """
tell application "System Events"
    set frontApp to first application process whose frontmost is true
    set appName to name of frontApp
    if (count of windows of frontApp) > 0 then
        set isFull to value of attribute "AXFullScreen" of window 1 of frontApp
        if isFull is false then
            set value of attribute "AXFullScreen" of window 1 of frontApp to true
            return "entered:" & appName
        end if
    end if
    return "unchanged"
end tell
""".strip()

_MACOS_EXIT_FULLSCREEN_SCRIPT = """
on run argv
    set targetApp to item 1 of argv
    tell application "System Events"
        if exists application process targetApp then
            set proc to application process targetApp
            if (count of windows of proc) > 0 then
                set isFull to value of attribute "AXFullScreen" of window 1 of proc
                if isFull is true then
                    set value of attribute "AXFullScreen" of window 1 of proc to false
                    return "exited"
                end if
            end if
        end if
        return "unchanged"
    end tell
end run
""".strip()


def _run_macos_fullscreen_script(
    script: str, *args: str, timeout: float = 2.0
) -> subprocess.CompletedProcess[str] | None:
    cmd = ["/usr/bin/osascript", "-e", script, *args]
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _should_auto_fullscreen() -> bool:
    if sys.platform != "darwin":
        return False
    if _fixture_scenario() is not None:
        return False
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    return True


def _enter_macos_fullscreen() -> str | None:
    res = _run_macos_fullscreen_script(_MACOS_ENTER_FULLSCREEN_SCRIPT)
    if res is None or res.returncode != 0:
        return None
    out = res.stdout.strip()
    if out.startswith("entered:"):
        app_name = out.split(":", 1)[1].strip()
        return app_name or None
    return None


def _exit_macos_fullscreen(app_name: str) -> bool:
    res = _run_macos_fullscreen_script(_MACOS_EXIT_FULLSCREEN_SCRIPT, app_name)
    return bool(res is not None and res.returncode == 0 and res.stdout.strip() == "exited")


@contextlib.contextmanager
def _macos_fullscreen_guard(*, enabled: bool = True):
    entered_app = _enter_macos_fullscreen() if (enabled and _should_auto_fullscreen()) else None
    try:
        yield entered_app
    finally:
        if entered_app is not None:
            _exit_macos_fullscreen(entered_app)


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


@dataclass(frozen=True)
class FeedContext:
    station_id: str
    vault_path: str | None
    vault_disabled: bool
    cycle: int
    version: str = VERSION


@dataclass(frozen=True)
class FeedSpec:
    key: str
    panel: str
    fetch: Callable[[FeedContext], object]
    ttl: timedelta | None = None
    rotate_on_next: bool = False
    retry_if_missing_on_next: bool = False
    apply: Callable[[WatchboardState, PanelState[Any], object], None] | None = None


def _apply_hermes(_state: WatchboardState, panel: PanelState[Any], result: object) -> None:
    panel.data = result
    panel.failed = result is HermesStatus.UNAVAILABLE


def _apply_air(state: WatchboardState, panel: PanelState[Any], result: object) -> None:
    if isinstance(result, tuple) and len(result) == 2:
        reading, stations = result
        if reading is None:
            panel.failed = True
        else:
            panel.data = reading
            panel.failed = False
            state.air_stations = tuple(stations) if stations else ()
        return
    panel.data = result
    panel.failed = False


FEED_REGISTRY: tuple[FeedSpec, ...] = (
    FeedSpec("hermes", "NETWORK, EGRESS & LOCAL NODE", lambda _c: gateway_status(), apply=_apply_hermes),
    FeedSpec("host", "NETWORK, EGRESS & LOCAL NODE", lambda _c: check_host_local()),
    FeedSpec("net_local", "NETWORK, EGRESS & LOCAL NODE", lambda _c: check_network_local()),
    FeedSpec(
        "obsidian",
        "OBSIDIAN VAULT · READ-ONLY",
        lambda c: _obsidian_job(c.vault_path, c.vault_disabled, c.cycle),
        rotate_on_next=True,
    ),
    FeedSpec(
        "air",
        "BANGKOK AIR & ENV",
        lambda c: fetch_air_with_stations(c.station_id, version=c.version),
        apply=_apply_air,
    ),
    FeedSpec("weather", "BANGKOK AIR & ENV", lambda c: fetch_weather_and_trend(version=c.version)),
    FeedSpec("fx", "DATA & STATISTICS", lambda c: fetch_fx(version=c.version)),
    FeedSpec(
        "wiki",
        "WORLD RESEARCH PULSE / KNOWLEDGE & REFERENCE",
        lambda c: fetch_wikipedia_featured(version=c.version),
    ),
    FeedSpec("hn", "WORLD RESEARCH PULSE", lambda c: fetch_hn_top(version=c.version, limit=10)),
    FeedSpec("egress", "NETWORK, EGRESS & LOCAL NODE", lambda c: fetch_egress(version=c.version)),
    FeedSpec(
        "macro",
        "DATA & STATISTICS",
        lambda c: fetch_worldbank_all(version=c.version),
        ttl=MACRO_CACHE_TTL,
        retry_if_missing_on_next=True,
    ),
)
FEED_BY_KEY: dict[str, FeedSpec] = {spec.key: spec for spec in FEED_REGISTRY}


def _cache_fresh(panel: PanelState[Any], ttl: timedelta | None, now_dt: datetime) -> bool:
    return (
        ttl is not None
        and panel.data is not None
        and not panel.failed
        and panel.updated_at is not None
        and (now_dt - panel.updated_at) < ttl
    )


def _panel_jobs(
    args,
    vault_path: str | None,
    vault_disabled: bool,
    cycle: int,
    *,
    state: WatchboardState | None = None,
    now_dt: datetime | None = None,
    force: bool = True,
) -> dict[str, Callable[[], object]]:
    ctx = FeedContext(
        station_id=args.station,
        vault_path=vault_path,
        vault_disabled=vault_disabled,
        cycle=cycle,
        version=VERSION,
    )
    jobs: dict[str, Callable[[], object]] = {}
    for spec in FEED_REGISTRY:
        if (
            not force
            and state is not None
            and now_dt is not None
            and _cache_fresh(getattr(state, spec.key), spec.ttl, now_dt)
        ):
            continue
        jobs[spec.key] = lambda f=spec.fetch, c=ctx: f(c)
    return jobs


def _apply_result(state: WatchboardState, key: str, result: object, stamp: datetime) -> None:
    spec = FEED_BY_KEY[key]
    panel: PanelState[Any] = getattr(state, key)
    panel.checking = False
    panel.updated_at = stamp
    if result is None:
        panel.failed = True
        return
    if spec.apply is not None:
        spec.apply(state, panel, result)
        return
    panel.data = result
    panel.failed = False


def _expire_timed_out_jobs(
    state: WatchboardState,
    pending: dict[str, float],
    now_mono: float,
    timeout_secs: float = JOB_TIMEOUT_SECS,
) -> list[str]:
    expired = [key for key, started in pending.items() if (now_mono - started) >= timeout_secs]
    for key in expired:
        pending.pop(key, None)
        panel: PanelState = getattr(state, key)
        panel.checking = False
        panel.failed = True
    if expired and not pending:
        state.syncing = False
    return expired


def _next_wait_secs(
    now_dt: datetime,
    now_mono: float,
    due: float,
    pending: dict[str, float],
    timeout_secs: float = JOB_TIMEOUT_SECS,
) -> float:
    secs_to_minute = 60.0 - (now_dt.second + now_dt.microsecond / 1_000_000.0) + 0.05
    candidates = [secs_to_minute, due - now_mono]
    if pending:
        candidates.append(min((started + timeout_secs) - now_mono for started in pending.values()))
    return max(0.05, min(candidates))


def _wake(wake_fd: int | None) -> None:
    if wake_fd is None:
        return
    try:
        os.write(wake_fd, b"\x01")
    except OSError:
        pass


def _spawn_job(key: str, fn, output: queue.SimpleQueue, wake_fd: int | None = None, gen: int = 0) -> None:
    def runner():
        try:
            result = fn()
        except Exception:
            result = None
        output.put((key, gen, result, datetime.now(BKK)))
        _wake(wake_fd)

    threading.Thread(target=runner, daemon=True).start()


def _next_brightness(current: str) -> str:
    try:
        idx = BRIGHTNESS_ORDER.index(current)
    except ValueError:
        return BRIGHTNESS_ORDER[0]
    return BRIGHTNESS_ORDER[(idx + 1) % len(BRIGHTNESS_ORDER)]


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

    fixture = _fixture_scenario()
    fixtures_mod = None
    output: queue.SimpleQueue = queue.SimpleQueue()
    if fixture is not None:
        from tools import fixtures as fixtures_mod

        vault_path, vault_disabled = (None, True)
        state = fixtures_mod.build_state(fixture, version=VERSION, station_id=args.station)
        if args.no_vault:
            state.obsidian = PanelState(
                data=_obsidian_job(None, True, 0),
                updated_at=state.now,
                failed=False,
                checking=False,
            )
        due = time.monotonic() + args.interval * 60
    else:
        vault_path, vault_disabled = _resolve_vault(args)
        state = WatchboardState(
            version=VERSION,
            station_id=args.station,
            now=datetime.now(BKK),
        )
        due = 0.0

    pending: dict[str, float] = {}
    job_gen: dict[str, int] = {}
    command = ""
    last_frame = None
    last_minute = None
    dirty = True

    def launch(key: str, fn) -> None:
        gen = job_gen.get(key, 0) + 1
        job_gen[key] = gen
        pending[key] = time.monotonic()
        getattr(state, key).checking = True
        _spawn_job(key, fn, output, wake_fd=wake_w, gen=gen)

    def start_full_refresh(force: bool = False):
        nonlocal due, dirty
        now_dt = datetime.now(BKK)
        if fixture is not None and fixtures_mod is not None:
            include_macro = force or not _cache_fresh(state.macro, FEED_BY_KEY["macro"].ttl, now_dt)
            jobs = fixtures_mod.fixture_jobs(
                fixture,
                station_id=args.station,
                cycle=state.cycle,
                include_macro=include_macro,
            )
        else:
            jobs = _panel_jobs(
                args,
                vault_path,
                vault_disabled,
                state.cycle,
                state=state,
                now_dt=now_dt,
                force=force,
            )
        state.syncing = True
        for key, fn in jobs.items():
            if key in pending:
                continue
            launch(key, fn)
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
            if _expire_timed_out_jobs(state, pending, now_mono):
                dirty = True
            if now_mono >= due:
                start_full_refresh(force=False)

            while not output.empty():
                key, gen, result, stamp = output.get_nowait()
                if gen != job_gen.get(key):
                    continue
                pending.pop(key, None)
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

            # Sleep completely until input, worker completion, resize, next minute tick, job timeout, or refresh due.
            wait_secs = _next_wait_secs(now_dt, time.monotonic(), due, pending)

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
                        elif cmd in HIDDEN:
                            state.hidden = not state.hidden
                        elif cmd in NEXT:
                            state.cycle += 1
                            ctx = FeedContext(args.station, vault_path, vault_disabled, state.cycle, VERSION)
                            fixture_next = (
                                fixtures_mod.fixture_jobs(
                                    fixture,
                                    station_id=args.station,
                                    cycle=state.cycle,
                                    include_macro=True,
                                )
                                if fixture is not None and fixtures_mod is not None
                                else None
                            )
                            for spec in FEED_REGISTRY:
                                should_run = spec.rotate_on_next or (
                                    spec.retry_if_missing_on_next and getattr(state, spec.key).data is None
                                )
                                if not should_run or spec.key in pending:
                                    continue
                                fn = (
                                    fixture_next[spec.key]
                                    if fixture_next is not None
                                    else (lambda f=spec.fetch, c=ctx: f(c))
                                )
                                launch(spec.key, fn)
                                if spec.retry_if_missing_on_next:
                                    state.syncing = True
                    elif key == "\t":
                        brightness = _next_brightness(brightness)
                        styles = _init_styles(screen, brightness=brightness)
                        screen.clearok(True)
                        last_frame = None
                        dirty = True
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
    fixture = _fixture_scenario()
    if fixture is not None:
        from tools import fixtures

        state = fixtures.build_state(fixture, version=VERSION, station_id=args.station)
        if args.no_vault:
            state.obsidian = PanelState(
                data=_obsidian_job(None, True, 0),
                updated_at=state.now,
                failed=False,
                checking=False,
            )
        return render_plain(state)

    vault_path, vault_disabled = _resolve_vault(args)
    output: queue.SimpleQueue = queue.SimpleQueue()
    state = WatchboardState(
        version=VERSION,
        station_id=args.station,
        now=datetime.now(BKK),
    )
    jobs = _panel_jobs(args, vault_path, vault_disabled, cycle=0, force=True)
    for key, fn in jobs.items():
        _spawn_job(key, fn, output, wake_fd=None)

    remaining = len(jobs)
    deadline = time.monotonic() + 12.0
    while remaining > 0:
        timeout = max(0.05, deadline - time.monotonic())
        if time.monotonic() >= deadline:
            break
        try:
            key, _gen, result, stamp = output.get(timeout=timeout)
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
        choices=BRIGHTNESS_ORDER,
        default="low",
        help="IPS display brightness preset (default: low)",
    )
    args = parser.parse_args()
    if not 1 <= args.interval <= 1440:
        parser.error("--interval must be 1–1440 minutes")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", args.station):
        parser.error("invalid Air4Thai station ID")
    fixture = _fixture_scenario()
    if fixture is not None:
        from tools import fixtures

        if fixture not in fixtures.SCENARIOS:
            parser.error(
                f"invalid SOSINT_FIXTURE {fixture!r}; expected one of: {', '.join(fixtures.SCENARIOS)}"
            )
    if args.once:
        print(run_once(args))
        return
    if not (os.isatty(0) and os.isatty(1)):
        parser.error("interactive terminal required; use --once for plain output")
    try:
        with _macos_fullscreen_guard(enabled=fixture is None):
            curses.wrapper(fullscreen, args)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
