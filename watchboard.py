#!/usr/bin/env python3
"""A quiet, read-only Bangkok watchboard."""
import argparse
import curses
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import os
import queue
import re
import subprocess
import threading
import time
import unicodedata
from urllib.request import Request, urlopen

BKK = timezone(timedelta(hours=7))
PCD = "https://air4thai.pcd.go.th/services/getNewAQI_JSON.php"
MODEL = ("https://air-quality-api.open-meteo.com/v1/air-quality?"
         "latitude=13.7563&longitude=100.5018&current=pm2_5&"
         "domains=cams_global&timezone=Asia%2FBangkok")
QUIT = {"/exit", "/quit"}


@dataclass(frozen=True)
class Reading:
    value: float
    source: str
    timestamp: datetime


def measurement(value, source, stamp):
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("invalid PM2.5")
    timestamp = datetime.fromisoformat(stamp)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=BKK)
    return Reading(value, source, timestamp.astimezone(BKK))


def station_reading(data, station_id):
    for station in data["stations"]:
        if str(station.get("stationID", "")).lower() == station_id.lower():
            sample = station["AQILast"]
            label = station.get("areaEN") or station.get("nameEN") or station_id
            return measurement(sample["PM25"]["value"], f"Air4Thai {station_id} · {label}",
                               f'{sample["date"]}T{sample["time"]}')
    raise ValueError("station missing")


def model_reading(data):
    current = data["current"]
    return measurement(current["pm2_5"], "Open-Meteo / CAMS · model estimate, not a station",
                       current["time"])


def fetch(url):
    req = Request(url, headers={"User-Agent": "sOSINT/0.1", "Accept": "application/json"})
    with urlopen(req, timeout=5) as response:
        payload = response.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("feed too large")
    return json.loads(payload)


def is_old(reading, now):
    age = now - reading.timestamp
    return age > timedelta(hours=3) or age < -timedelta(minutes=30)


def source_check(station_id):
    for url, parser in [(PCD, lambda data: station_reading(data, station_id)),
                        (MODEL, model_reading)]:
        try:
            reading = parser(fetch(url))
            if not is_old(reading, datetime.now(BKK)):
                return reading
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return None


def gateway_status():
    service = f"gui/{os.getuid()}/ai.hermes.gateway"
    try:
        result = subprocess.run(["/bin/launchctl", "print", service], capture_output=True,
                                text=True, errors="replace", timeout=3)
        if result.returncode != 0:
            return "Local gateway status unavailable"
        if re.search(r"^\s*state\s*=\s*running\s*$", result.stdout, re.M):
            return "Local gateway running"
        if re.search(r"^\s*state\s*=", result.stdout, re.M):
            return "Local gateway not running"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "Local gateway status unavailable"


def worker(station_id, output):
    # Emit independently so slow network requests do not delay local status.
    output.put(("hermes", gateway_status(), datetime.now(BKK)))
    output.put(("air", source_check(station_id), datetime.now(BKK)))


def safe_label(value):
    return "".join(c for c in str(value) if not unicodedata.category(c).startswith("C"))


def board(reading, failed, hermes, hermes_checked, now):
    lines = ["sOSINT   /   BANGKOK", now.strftime("%a %d %b  %H:%M") + " ICT", ""]
    if reading:
        tag = " · STALE" if failed or is_old(reading, now) else ""
        lines += [f"PM2.5    {reading.value:g} µg/m³{tag}",
                  f"         {safe_label(reading.source)}",
                  f'         Reading {reading.timestamp:%d %b %H:%M} ICT']
    else:
        lines += ["PM2.5    " + ("Unavailable" if failed else "Checking…"), "", ""]
    lines += ["", f"HERMES   {hermes}"]
    if hermes_checked:
        lines.append(f"         Checked {hermes_checked:%H:%M} ICT · local service only")
    return lines


def fullscreen(screen, args):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    ink = curses.A_DIM
    if curses.has_colors():
        curses.start_color()
        if curses.COLORS >= 256:
            curses.init_pair(1, 245, 232)
        else:
            curses.init_pair(1, curses.COLOR_WHITE, curses.COLOR_BLACK)
        ink |= curses.color_pair(1)
        screen.bkgd(" ", curses.color_pair(1))
    screen.timeout(250)
    output = queue.SimpleQueue()
    reading = None
    failed = False
    hermes = "Checking…"
    checked = None
    due = 0
    active = False
    command = ""
    last_frame = None
    while True:
        if not active and time.monotonic() >= due:
            active = True
            threading.Thread(target=worker, args=(args.station, output), daemon=True).start()
        while not output.empty():
            kind, result, stamp = output.get_nowait()
            if kind == "hermes":
                hermes, checked = result, stamp
            else:
                failed = result is None
                if result is not None:
                    reading = result
                active = False
                due = time.monotonic() + args.interval * 60
        rows, cols = screen.getmaxyx()
        lines = board(reading, failed, hermes, checked, datetime.now(BKK))
        lines += ["", f"> {command}" if command else "/exit or /quit to close"]
        frame = (rows, cols, tuple(lines))
        if frame != last_frame:
            screen.erase()
            for index, line in enumerate(lines[:rows]):
                if cols > 1:
                    try:
                        screen.addnstr(index, 0, line, cols - 1, ink)
                    except curses.error:
                        pass
            screen.refresh()
            last_frame = frame
        try:
            key = screen.get_wch()
        except curses.error:
            continue
        if key in ("\r", "\n", curses.KEY_ENTER):
            if command.strip().lower() in QUIT:
                return
            command = ""
        elif key in ("\x04",):
            return
        elif key in ("\x7f", "\b", curses.KEY_BACKSPACE):
            command = command[:-1]
        elif isinstance(key, str) and key.isprintable() and len(command) < 48:
            command += key
        elif key == curses.KEY_RESIZE:
            last_frame = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--station", default="50t", help="Air4Thai station ID (default: 50t)")
    parser.add_argument("--interval", type=int, default=15, metavar="MINUTES")
    parser.add_argument("--once", action="store_true", help="Print one live check and return")
    args = parser.parse_args()
    if not 1 <= args.interval <= 1440:
        parser.error("--interval must be 1–1440 minutes")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", args.station):
        parser.error("invalid Air4Thai station ID")
    if args.once:
        status = gateway_status()
        stamp = datetime.now(BKK)
        reading = source_check(args.station)
        print("\n".join(board(reading, reading is None, status, stamp, datetime.now(BKK))))
        return
    if not (os.isatty(0) and os.isatty(1)):
        parser.error("interactive terminal required; use --once for plain output")
    try:
        curses.wrapper(fullscreen, args)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
