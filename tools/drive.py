#!/usr/bin/env python3
"""Offline frame renderer and golden-file driver for sOSINT."""
from __future__ import annotations

import argparse
import difflib
import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from layout import PANEL_BUILDERS, StyledLine, display_width, render_grid
from tools.fixtures import GOLDEN_SIZES, SCENARIOS, build_state

SIZE_RE = re.compile(r"^(\d+)x(\d+)$")
KEY_ESCAPE_RE = re.compile(r"\\(r|n|t|\\|x[0-9a-fA-F]{2})")
DEFAULT_GOLDEN_DIR = os.path.join(REPO_ROOT, "tests", "golden")
BRIGHTNESS_CHOICES = ("low", "ultra", "normal")
ALT_ENTER = b"\x1b[?1049h"
ALT_EXIT = b"\x1b[?1049l"
CURSOR_HIDE = b"\x1b[?25l"
CURSOR_SHOW = b"\x1b[?25h"


def parse_size(spec: str) -> tuple[int, int]:
    match = SIZE_RE.match(spec.strip().lower())
    if not match:
        raise ValueError(f"invalid size {spec!r} (expected ROWSxCOLS, e.g. 60x210)")
    rows, cols = int(match.group(1)), int(match.group(2))
    if rows < 1 or cols < 2:
        raise ValueError(f"size {spec!r} out of range (expected rows >= 1, cols >= 2)")
    return (rows, cols)


def compute_metrics(
    styled_lines: list[StyledLine],
    rows: int,
    cols: int,
    brightness: str = "low",
) -> dict[str, object]:
    text_lines = ["".join(text for text, _ in line) for line in styled_lines]
    width_limit = max(1, cols - 1)
    widths = [display_width(line) for line in text_lines]
    max_width = max(widths, default=0)
    overflow_lines = sum(1 for w in widths if w > width_limit)
    body_slice = text_lines[2:-1] if len(text_lines) >= 3 else []
    non_blank_body_rows = sum(1 for line in body_slice if line.strip("│┌┐└┘─ "))
    body_rows = len(body_slice)
    fill_ratio = round(non_blank_body_rows / body_rows, 3) if body_rows > 0 else 0.0
    styles_used = sorted({style for line in styled_lines for _, style in line})
    return {
        "rows": rows,
        "cols": cols,
        "rows_rendered": len(text_lines),
        "max_width": max_width,
        "width_limit": width_limit,
        "overflow_lines": overflow_lines,
        "body_rows": body_rows,
        "non_blank_body_rows": non_blank_body_rows,
        "fill_ratio": fill_ratio,
        "styles_used": styles_used,
        "brightness": brightness,
    }


def render_fixture_frame(
    scenario: str,
    rows: int,
    cols: int,
    *,
    brightness: str = "low",
    command: str = "",
    cycle: int = 0,
) -> tuple[list[str], dict[str, object]]:
    state = build_state(scenario, cycle=cycle)
    styled_lines = render_grid(state, rows, cols, command=command)
    text_lines = ["".join(text for text, _ in line) for line in styled_lines]
    metrics = compute_metrics(styled_lines, rows, cols, brightness=brightness)
    return (text_lines, metrics)


def golden_filename(scenario: str, rows: int, cols: int) -> str:
    return f"{scenario}@{rows}x{cols}.txt"


def write_golden(golden_dir: str = DEFAULT_GOLDEN_DIR) -> list[dict[str, object]]:
    os.makedirs(golden_dir, exist_ok=True)
    summaries: list[dict[str, object]] = []
    for scenario in SCENARIOS:
        for rows, cols in GOLDEN_SIZES:
            lines, metrics = render_fixture_frame(scenario, rows, cols)
            path = os.path.join(golden_dir, golden_filename(scenario, rows, cols))
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(lines) + "\n")
            summaries.append({"scenario": scenario, "file": os.path.basename(path), **metrics})
    return summaries


def check_golden(golden_dir: str = DEFAULT_GOLDEN_DIR) -> list[str]:
    issues: list[str] = []
    for scenario in SCENARIOS:
        for rows, cols in GOLDEN_SIZES:
            name = golden_filename(scenario, rows, cols)
            path = os.path.join(golden_dir, name)
            lines, metrics = render_fixture_frame(scenario, rows, cols)
            if metrics["overflow_lines"]:
                issues.append(
                    f"{name}: overflow ({metrics['overflow_lines']} line(s) > {metrics['width_limit']})"
                )
            if metrics["rows_rendered"] > rows:
                issues.append(f"{name}: height overflow ({metrics['rows_rendered']} > {rows})")
            if not os.path.isfile(path):
                issues.append(f"{name}: missing golden file ({path})")
                continue
            with open(path, encoding="utf-8") as handle:
                expected = handle.read().splitlines()
            if expected != lines:
                diff = "".join(
                    difflib.unified_diff(
                        [line + "\n" for line in expected],
                        [line + "\n" for line in lines],
                        fromfile=f"golden/{name}",
                        tofile=f"actual/{name}",
                    )
                )
                issues.append(diff.rstrip("\n"))
    return issues


def _decode_keys(spec: str) -> bytes:
    def _replace(match: re.Match[str]) -> str:
        tok = match.group(1)
        if tok == "r":
            return "\r"
        if tok == "n":
            return "\n"
        if tok == "t":
            return "\t"
        if tok == "\\":
            return "\\"
        return chr(int(tok[1:], 16))

    return KEY_ESCAPE_RE.sub(_replace, spec).encode("utf-8")


def _set_winsize(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _write_all(fd: int, data: bytes, timeout_secs: float = 2.0) -> None:
    view = memoryview(data)
    written = 0
    deadline = time.monotonic() + timeout_secs
    while written < len(view):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out writing keys to PTY")
        try:
            sent = os.write(fd, view[written:])
            written += sent
        except BlockingIOError:
            select.select([], [fd], [], min(0.05, remaining))


def run_pty_session(
    *,
    scenario: str = "full",
    size: tuple[int, int] = (60, 210),
    resize_to: tuple[int, int] | None = None,
    keys: str = "/exit\r",
    idle_secs: float = 0.0,
    brightness: str = "low",
    timeout_secs: float = 10.0,
    launcher: str | None = None,
    extra_args: list[str] | None = None,
) -> dict[str, object]:
    rows, cols = size
    master_fd, slave_fd = pty.openpty()
    _set_winsize(slave_fd, rows, cols)

    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    env["SOSINT_FIXTURE"] = scenario

    cmd = [launcher or os.path.join(REPO_ROOT, "sOSINT"), "--brightness", brightness, *(extra_args or [])]
    start_time = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=env,
        cwd=REPO_ROOT,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave_fd)
    os.set_blocking(master_fd, False)

    raw = bytearray()
    eof = False
    reaped = False
    timed_out = False
    exit_code: int | None = None
    cpu_user = 0.0
    cpu_sys = 0.0
    resized_output_bytes = 0
    idle_output_bytes = 0

    def _drain(duration_secs: float, stop_when=None) -> None:
        nonlocal eof
        if eof or duration_secs <= 0:
            return
        deadline = time.monotonic() + duration_secs
        while not eof:
            if stop_when is not None and stop_when():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                ready, _, _ = select.select([master_fd], [], [], min(0.05, remaining))
            except InterruptedError:
                continue
            if not ready:
                continue
            while True:
                try:
                    chunk = os.read(master_fd, 65536)
                except BlockingIOError:
                    break
                except OSError:
                    eof = True
                    break
                if not chunk:
                    eof = True
                    break
                raw.extend(chunk)
                if stop_when is not None and stop_when():
                    return

    def _reap(status: int, ru) -> None:
        nonlocal reaped, exit_code, cpu_user, cpu_sys
        reaped = True
        exit_code = os.waitstatus_to_exitcode(status)
        proc.returncode = exit_code
        cpu_user = round(ru.ru_utime, 6)
        cpu_sys = round(ru.ru_stime, 6)

    try:
        _drain(
            min(3.0, timeout_secs),
            stop_when=lambda: ALT_ENTER in raw and b"BANGKOK WATCHBOARD" in raw,
        )
        _drain(0.1)

        if resize_to is not None:
            before = len(raw)
            _set_winsize(master_fd, resize_to[0], resize_to[1])
            try:
                os.kill(proc.pid, signal.SIGWINCH)
            except ProcessLookupError:
                pass
            _drain(1.5, stop_when=lambda: len(raw) > before)
            _drain(0.15)
            resized_output_bytes = len(raw) - before

        if idle_secs > 0:
            before = len(raw)
            _drain(idle_secs)
            idle_output_bytes = len(raw) - before

        if keys:
            try:
                _write_all(master_fd, _decode_keys(keys), timeout_secs=min(2.0, timeout_secs))
            except OSError:
                pass

        wait_deadline = time.monotonic() + timeout_secs
        while not reaped:
            wpid, status, ru = os.wait4(proc.pid, os.WNOHANG)
            if wpid == proc.pid:
                _reap(status, ru)
                break
            if time.monotonic() >= wait_deadline:
                timed_out = True
                try:
                    os.kill(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                term_deadline = time.monotonic() + 0.5
                while time.monotonic() < term_deadline:
                    wpid, status, ru = os.wait4(proc.pid, os.WNOHANG)
                    if wpid == proc.pid:
                        _reap(status, ru)
                        break
                    _drain(0.05)
                if not reaped:
                    try:
                        os.kill(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    _, status, ru = os.wait4(proc.pid, 0)
                    _reap(status, ru)
                break
            _drain(0.05)

        _drain(0.1)
    finally:
        if not reaped:
            try:
                os.kill(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                _, status, ru = os.wait4(proc.pid, 0)
                _reap(status, ru)
            except ChildProcessError:
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass

    elapsed_secs = round(time.monotonic() - start_time, 4)
    alt_enter_pos = raw.find(ALT_ENTER)
    alt_exit_pos = raw.rfind(ALT_EXIT)
    curs_hide_pos = raw.find(CURSOR_HIDE)
    curs_show_pos = raw.rfind(CURSOR_SHOW)

    return {
        "scenario": scenario,
        "size": f"{rows}x{cols}",
        "resize_to": f"{resize_to[0]}x{resize_to[1]}" if resize_to is not None else None,
        "keys": keys,
        "idle_secs": idle_secs,
        "brightness": brightness,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "elapsed_secs": elapsed_secs,
        "cpu_user_secs": cpu_user,
        "cpu_sys_secs": cpu_sys,
        "cpu_total_secs": round(cpu_user + cpu_sys, 6),
        "entered_alt_screen": alt_enter_pos != -1,
        "exited_alt_screen": alt_enter_pos != -1 and alt_exit_pos > alt_enter_pos,
        "cursor_hidden": curs_hide_pos != -1,
        "cursor_restored": curs_show_pos != -1 and (curs_hide_pos == -1 or curs_show_pos > curs_hide_pos),
        "rendered_watchboard": b"BANGKOK WATCHBOARD" in raw,
        "resized_output_bytes": resized_output_bytes,
        "idle_output_bytes": idle_output_bytes,
        "total_output_bytes": len(raw),
    }


def check_pty_result(result: dict[str, object], *, max_cpu: float = 0.5) -> list[str]:
    failures: list[str] = []
    if result.get("exit_code") != 0:
        failures.append(f"exit_code={result.get('exit_code')} (expected 0)")
    if result.get("timed_out"):
        failures.append("session timed out")
    if not result.get("rendered_watchboard"):
        failures.append("watchboard header was not rendered")
    if not result.get("entered_alt_screen"):
        failures.append("did not enter alternate screen")
    if not result.get("exited_alt_screen"):
        failures.append("did not exit alternate screen")
    if not result.get("cursor_restored"):
        failures.append("cursor was not restored")
    if result.get("resize_to") is not None and int(result.get("resized_output_bytes") or 0) <= 0:
        failures.append("resize produced no redraw output")
    cpu_total = float(result.get("cpu_total_secs") or 0.0)
    if cpu_total > max_cpu:
        failures.append(f"cpu_total_secs={cpu_total:.6f} exceeded max_cpu={max_cpu}")
    return failures


def _cmd_pty(args: argparse.Namespace) -> int:
    try:
        size = parse_size(args.size)
        resize_to = parse_size(args.resize) if args.resize else None
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result = run_pty_session(
        scenario=args.scenario,
        size=size,
        resize_to=resize_to,
        keys=args.keys,
        idle_secs=args.idle,
        brightness=args.brightness,
        timeout_secs=args.timeout,
    )
    print(json.dumps(result, indent=2))
    if args.check:
        failures = check_pty_result(result, max_cpu=args.max_cpu)
        if failures:
            for item in failures:
                print(f"FAIL: {item}", file=sys.stderr)
            return 1
    return 0


def _cmd_map(_args: argparse.Namespace) -> int:
    from watchboard import FEED_REGISTRY

    print(f"{'PANEL':<30} {'BUILDER':<26} FEEDS")
    print("-" * 92)
    for title, builder_name, _ in PANEL_BUILDERS:
        entries: list[str] = []
        for spec in FEED_REGISTRY:
            panels = [part.strip() for part in spec.panel.split("/")]
            if title not in panels:
                continue
            flags: list[str] = []
            if spec.ttl is not None:
                hours = spec.ttl.total_seconds() / 3600.0
                flags.append(f"ttl={hours:g}h")
            if spec.rotate_on_next:
                flags.append("/next")
            if spec.retry_if_missing_on_next:
                flags.append("retry:/next")
            entries.append(f"{spec.key}({','.join(flags)})" if flags else spec.key)
        feeds_col = ", ".join(entries) if entries else "(derived from wiki + cards)"
        print(f"{title:<30} {builder_name:<26} {feeds_col}")
    return 0


def _cmd_frame(args: argparse.Namespace) -> int:
    try:
        rows, cols = parse_size(args.size)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    lines, metrics = render_fixture_frame(
        args.scenario,
        rows,
        cols,
        brightness=args.brightness,
        command=args.command,
        cycle=args.cycle,
    )
    if args.output:
        os.makedirs(os.path.dirname(os.path.realpath(args.output)), exist_ok=True)
        with open(args.output, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
    if args.metrics_only:
        print(json.dumps(metrics, indent=2))
    else:
        print("\n".join(lines))
        if args.metrics:
            summary = (
                f"[{args.scenario} {rows}x{cols} brightness={args.brightness}] "
                f"rows={metrics['rows_rendered']}/{rows} "
                f"max_w={metrics['max_width']}/{metrics['width_limit']} "
                f"overflow={metrics['overflow_lines']} "
                f"fill={metrics['non_blank_body_rows']}/{metrics['body_rows']} "
                f"({metrics['fill_ratio'] * 100:.1f}%)"
            )
            print(summary, file=sys.stderr)
    if args.check and (metrics["overflow_lines"] > 0 or metrics["rows_rendered"] > rows):
        return 1
    return 0


def _cmd_update_golden(args: argparse.Namespace) -> int:
    summaries = write_golden(args.dir)
    print(f"Wrote {len(summaries)} golden frames to {args.dir}")
    for entry in summaries:
        fill_pct = float(entry["fill_ratio"]) * 100.0
        print(
            f"  {entry['file']:<34} "
            f"max_w={entry['max_width']:>3}/{entry['width_limit']:<3} "
            f"fill={entry['non_blank_body_rows']:>2}/{entry['body_rows']:<2} ({fill_pct:5.1f}%)"
        )
    return 0


def _cmd_check_golden(args: argparse.Namespace) -> int:
    issues = check_golden(args.dir)
    if issues:
        for issue in issues:
            print(issue, file=sys.stderr)
        print(f"Found {len(issues)} golden frame issue(s).", file=sys.stderr)
        return 1
    total = len(SCENARIOS) * len(GOLDEN_SIZES)
    print(f"{total} golden frames OK.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_frame = sub.add_parser("frame", help="Render one offline fixture frame")
    p_frame.add_argument("--scenario", choices=SCENARIOS, default="full")
    p_frame.add_argument("--size", default="60x210", help="ROWSxCOLS (default: 60x210)")
    p_frame.add_argument("--brightness", choices=BRIGHTNESS_CHOICES, default="low")
    p_frame.add_argument("--command", default="")
    p_frame.add_argument("--cycle", type=int, default=0)
    p_frame.add_argument("--metrics", action="store_true", help="Print frame metrics to stderr")
    p_frame.add_argument("--metrics-only", action="store_true", help="Print JSON metrics to stdout")
    p_frame.add_argument("--check", action="store_true", help="Exit 1 on width/height overflow")
    p_frame.add_argument("--output", default=None, help="Optional path to write rendered frame")
    p_frame.set_defaults(func=_cmd_frame)

    p_update = sub.add_parser("update-golden", help="Regenerate golden frames")
    p_update.add_argument("--dir", default=DEFAULT_GOLDEN_DIR)
    p_update.set_defaults(func=_cmd_update_golden)

    p_check = sub.add_parser("check-golden", help="Verify rendered frames match goldens")
    p_check.add_argument("--dir", default=DEFAULT_GOLDEN_DIR)
    p_check.set_defaults(func=_cmd_check_golden)

    p_pty = sub.add_parser("pty", help="Run ./sOSINT in a PTY and report terminal/CPU evidence")
    p_pty.add_argument("--scenario", choices=SCENARIOS, default="full")
    p_pty.add_argument("--size", default="60x210", help="ROWSxCOLS (default: 60x210)")
    p_pty.add_argument("--resize", default=None, help="Optional resize target ROWSxCOLS")
    p_pty.add_argument("--keys", default=r"/exit\r", help=r"Key sequence to send (default: /exit\r)")
    p_pty.add_argument("--idle", type=float, default=0.0, help="Seconds to stay idle before sending keys")
    p_pty.add_argument("--brightness", choices=BRIGHTNESS_CHOICES, default="low")
    p_pty.add_argument("--timeout", type=float, default=10.0)
    p_pty.add_argument("--max-cpu", type=float, default=0.5)
    p_pty.add_argument("--check", action="store_true", help="Exit 1 if any PTY assertion fails")
    p_pty.set_defaults(func=_cmd_pty)

    p_map = sub.add_parser("map", help="Print live panel -> builder -> feed registry map")
    p_map.set_defaults(func=_cmd_map)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
