#!/usr/bin/env python3
"""Read-only public OSINT feeds and local probes for sOSINT (stdlib only)."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import unicodedata
from urllib.request import Request, urlopen

BKK = timezone(timedelta(hours=7))

PCD_URL = "https://air4thai.pcd.go.th/services/getNewAQI_JSON.php"
OPENMETEO_AQ_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality?"
    "latitude=13.7563&longitude=100.5018&current=pm2_5&"
    "domains=cams_global&timezone=Asia%2FBangkok"
)
OPENMETEO_AQ_TREND_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality?"
    "latitude=13.7563&longitude=100.5018&"
    "current=pm2_5,pm10,us_aqi,ozone,nitrogen_dioxide&"
    "hourly=pm2_5&past_hours=24&forecast_hours=24&"
    "domains=cams_global&timezone=Asia%2FBangkok"
)
OPENMETEO_WX_URL = (
    "https://api.open-meteo.com/v1/forecast?"
    "latitude=13.7563&longitude=100.5018&"
    "current=temperature_2m,apparent_temperature,relative_humidity_2m,"
    "wind_speed_10m,pressure_msl,cloud_cover,uv_index&"
    "daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
    "sunrise,sunset,uv_index_max&forecast_days=4&timezone=Asia%2FBangkok"
)
FRANKFURTER_BASE = "https://api.frankfurter.app"
WORLDBANK_BASE = "https://api.worldbank.org/v2/country/THA/indicator"
WIKI_FEATURED_BASE = "https://en.wikipedia.org/api/rest_v1/feed/featured"
HN_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
IPSB_URL = "https://api.ip.sb/geoip"
IPINFO_URL = "https://ipinfo.io/json"

BKK_PREFERRED_STATIONS = ("50t", "02t", "59t", "61t", "52t", "54t", "05t", "10t", "11t")

FX_PAIR_SPECS = (
    ("USD", "USD", 1.0),
    ("EUR", "EUR", 1.0),
    ("GBP", "GBP", 1.0),
    ("SGD", "SGD", 1.0),
    ("AUD", "AUD", 1.0),
    ("CHF", "CHF", 1.0),
    ("100 JPY", "JPY", 100.0),
    ("1000 KRW", "KRW", 1000.0),
    ("CNY", "CNY", 1.0),
    ("MYR", "MYR", 1.0),
)

WORLDBANK_INDICATORS = [
    ("IT.NET.USER.ZS", "Internet Users", "%"),
    ("EG.FEC.RNEW.ZS", "Renewable Energy", "%"),
    ("NY.GDP.MKTP.KD.ZG", "GDP Growth", "%"),
    ("SP.URB.TOTL.IN.ZS", "Urban Population", "%"),
    ("IT.CEL.SETS.P2", "Mobile Subs / 100", ""),
    ("FP.CPI.TOTL.ZG", "CPI Inflation", "%"),
]

WIKI_SKIP_PREFIXES = (
    "Special:",
    "Portal:",
    "Wikipedia:",
    "File:",
    "Help:",
    "Category:",
    "Template:",
    "Talk:",
)

_METADATA_LINE_RE = re.compile(
    r"^(created(\s+(date|month|quarter|year|time|at))?|updated(\s+(date|at))?|modified(\s+(date|at))?|date|month|quarter|year|tags?|author|source|status|type|aliases?)\s*[:：]",
    re.IGNORECASE,
)
_DATAVIEW_LINE_RE = re.compile(r"^[A-Za-z0-9 _-]{1,28}::\s*")
_BARE_TAGS_RE = re.compile(r"^#[A-Za-z0-9_/-]+(\s+#[A-Za-z0-9_/-]+)*$")

_OS_INFO_CACHE: str | None = None

KNOWLEDGE_CARDS = [
    ("BGP FSM", "Idle → Connect → Active → OpenSent → OpenConfirm → Established. Stuck in Active usually means TCP/179 reachability or ASN mismatch."),
    ("CIDR Quick Ref", "/24 = 256 IPs (254 usable) · /26 = 64 · /27 = 32 · /28 = 16 · /30 = 4 (p2p) · /31 = 2 (RFC 3021)."),
    ("DNS Record Types", "A/AAAA address · CNAME alias · MX mail · TXT SPF/DKIM/DMARC · NS delegation · CAA cert authority · PTR reverse."),
    ("TLS 1.3 Handshake", "1-RTT full handshake (down from 2-RTT in 1.2). Removes static RSA, SHA-1, CBC, and compression; encrypts server cert."),
    ("HTTP Status Nuance", "401 unauthenticated vs 403 forbidden · 429 rate limited · 502 bad gateway · 503 unavailable · 504 upstream timeout."),
    ("TCP Flag Anatomy", "SYN open · ACK confirm · FIN graceful close · RST abort · PSH flush buffer · URG urgent pointer · ECE/CWR congestion."),
    ("macOS scutil", "scutil --dns prints active resolver order & scoped interfaces. Useful to verify whether VPN DNS overrides en0."),
    ("macOS launchctl", "launchctl print gui/$(id -u)/<label> shows local state, PID, and exit status without modifying or restarting services."),
    ("macOS lsof Ports", "lsof -iTCP -sTCP:LISTEN -n -P lists local listening TCP sockets with PID and numeric ports (no DNS slowdown)."),
    ("OSINT OPSEC", "Separate passive collection from active probing. Log source URL, UTC/ICT timestamp, and distinguish estimates from direct observations."),
    ("RFC 1918 Private", "10.0.0.0/8 · 172.16.0.0/12 · 192.168.0.0/16. CGNAT uses 100.64.0.0/10 (RFC 6598); link-local uses 169.254.0.0/16."),
    ("SPF / DMARC", "SPF lists authorized senders; DKIM signs headers/body; DMARC ties both to From: domain alignment with none/quarantine/reject."),
    ("IPv6 Key Prefixes", "::1 loopback · fe80::/10 link-local · fc00::/7 ULA private · 2000::/3 global unicast · ff00::/8 multicast."),
    ("HTTP/3 & QUIC", "Runs over UDP/443 with TLS 1.3 built in, removing TCP head-of-line blocking and enabling connection migration across networks."),
    ("Unix Load Avg", "1/5/15m EWMA of runnable + uninterruptible (D-state) threads. Compare against CPU core count, not just raw value."),
    ("ARP vs NDP", "IPv4 uses broadcast ARP to map IP→MAC on L2. IPv6 replaces it with multicast ICMPv6 Neighbor Discovery (NDP)."),
    ("CERT Transparency", "Public CT logs (RFC 6962) record issued TLS certs, exposing newly provisioned subdomains passively without touching targets."),
    ("Entropy & Passwords", "Diceware: 6 random words from a 7,776-word list ≈ 77.5 bits of entropy. Length beats clever symbol substitutions."),
    ("SSH Config Hygiene", "Use ControlMaster auto for fast multiplexing, IdentitiesOnly yes to avoid offering extra keys, and Ed25519 keys."),
    ("SQLite WAL Mode", "Write-Ahead Logging allows concurrent readers alongside one writer, avoiding 'database is locked' bursts in local tools."),
    ("DNS TTL Strategy", "Low TTL (60-300s) speeds failover; high TTL (3600-86400s) improves cache hit rate and shields origin during spikes."),
    ("CAP Theorem", "Under a network partition (P), a distributed data store must choose consistency (C) or availability (A) for each operation."),
]


@dataclass(frozen=True)
class Reading:
    value: float
    source: str
    timestamp: datetime


@dataclass(frozen=True)
class WeatherTrend:
    temperature_c: float | None
    humidity_pct: float | None
    wind_kmh: float | None
    trend_pm25: tuple[float, ...]
    trend_label: str = "CAMS 24h model trend"
    feels_like_c: float | None = None
    pressure_hpa: float | None = None
    cloud_pct: float | None = None
    uv_index: float | None = None
    sunrise: str = ""
    sunset: str = ""
    forecast_days: tuple[tuple[str, float, float, int | None, float | None], ...] = ()
    trend_past_pm25: tuple[float, ...] = ()
    trend_fcst_pm25: tuple[float, ...] = ()
    cams_aqi: int | None = None
    cams_pm10: float | None = None
    cams_o3: float | None = None
    cams_no2: float | None = None


@dataclass(frozen=True)
class ObsidianSummary:
    vault_name: str
    vault_path: str
    total_notes: int
    activity_7d: tuple[int, ...]
    recent_notes: tuple[tuple[str, str], ...]
    tasks: tuple[str, ...]
    resurfaced_title: str
    resurfaced_age: str
    resurfaced_excerpt: str
    status: str = "ok"
    modified_7d: int = 0
    modified_30d: int = 0
    top_folders: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class FxData:
    date: str
    usd_thb: float
    eur_thb: float
    jpy100_thb: float
    sgd_thb: float
    usd_thb_series: tuple[float, ...]
    pairs: tuple[tuple[str, float, float | None, tuple[float, ...]], ...] = ()


@dataclass(frozen=True)
class MacroData:
    indicator_id: str
    label: str
    unit: str
    latest_year: str
    latest_value: float
    series: tuple[float, ...]


@dataclass(frozen=True)
class WikiFeatured:
    date_label: str
    mostread: tuple[tuple[str, int], ...]
    tfa_title: str
    tfa_extract: str
    onthisday: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class EgressInfo:
    ip: str
    asn: str
    org: str
    city: str
    country: str
    source: str


@dataclass(frozen=True)
class NetworkLocal:
    interface: str
    gateway: str
    dns: str
    vpn_active: bool
    lat_1111_ms: int | None
    lat_8888_ms: int | None
    local_ip: str = ""
    dns_servers: tuple[str, ...] = ()
    lat_9999_ms: int | None = None
    tcp_listen: int | None = None
    tcp_estab: int | None = None
    listen_ports: tuple[str, ...] = ()


@dataclass(frozen=True)
class HostLocal:
    load: tuple[float, float, float]
    uptime: str
    disk_used_pct: int | None
    disk_free_gb: float | None
    mem_summary: str
    cpu_count: int = 0
    os_info: str = ""
    power_summary: str = ""


def clean_text(value: object) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = "".join(c for c in text if not unicodedata.category(c).startswith("C"))
    return re.sub(r"\s+", " ", text).strip()


def _safe_float(raw: object) -> float | None:
    if raw is None:
        return None
    try:
        val = float(raw)
        return val if math.isfinite(val) else None
    except (ValueError, TypeError):
        return None


def fetch_json(url: str, version: str = "0.1.0", timeout: int = 5, max_bytes: int = 2_000_000):
    req = Request(
        url,
        headers={"User-Agent": f"sOSINT/{version}", "Accept": "application/json"},
    )
    with urlopen(req, timeout=timeout) as response:
        payload = response.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise ValueError("feed too large")
    return json.loads(payload)


# ---------------------------------------------------------------------------
# Air quality & weather
# ---------------------------------------------------------------------------

def measurement(value, source: str, stamp: str) -> Reading:
    num = float(value)
    if not math.isfinite(num) or num < 0:
        raise ValueError("invalid PM2.5")
    timestamp = datetime.fromisoformat(stamp)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=BKK)
    return Reading(num, source, timestamp.astimezone(BKK))


def station_reading(data: dict, station_id: str) -> Reading:
    for station in data["stations"]:
        if str(station.get("stationID", "")).lower() == station_id.lower():
            sample = station["AQILast"]
            label = station.get("areaEN") or station.get("nameEN") or station_id
            return measurement(
                sample["PM25"]["value"],
                f"Air4Thai {station_id} · {label}",
                f'{sample["date"]}T{sample["time"]}',
            )
    raise ValueError("station missing")


def parse_bkk_stations(
    data: dict,
    primary_id: str,
    limit: int = 4,
) -> tuple[tuple[str, str, float], ...]:
    stations = data.get("stations")
    if not isinstance(stations, list):
        return ()
    primary_l = primary_id.lower()
    preferred_rank = {sid: idx for idx, sid in enumerate(BKK_PREFERRED_STATIONS)}
    candidates: list[tuple[int, str, str, float]] = []
    for st in stations:
        if not isinstance(st, dict):
            continue
        sid = clean_text(st.get("stationID") or "")
        sid_l = sid.lower()
        if not sid or sid_l == primary_l:
            continue
        area = clean_text(st.get("areaEN") or st.get("nameEN") or sid)
        is_bkk = sid_l in preferred_rank or "bangkok" in area.lower()
        if not is_bkk:
            continue
        sample = st.get("AQILast") or {}
        pm_raw = (sample.get("PM25") or {}).get("value")
        pm_val = _safe_float(pm_raw)
        if pm_val is None or pm_val < 0:
            continue
        short_area = area.split(",")[0].strip()
        rank = preferred_rank.get(sid_l, 100)
        candidates.append((rank, sid, short_area, pm_val))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return tuple((sid, area, val) for _, sid, area, val in candidates[:limit])


def model_reading(data: dict) -> Reading:
    current = data["current"]
    return measurement(
        current["pm2_5"],
        "Open-Meteo / CAMS · model estimate, not a station",
        current["time"],
    )


def is_old(reading: Reading, now: datetime) -> bool:
    age = now - reading.timestamp
    return age > timedelta(hours=3) or age < -timedelta(minutes=30)


def fetch_air_with_stations(
    station_id: str,
    version: str = "0.1.0",
) -> tuple[Reading | None, tuple[tuple[str, str, float], ...]]:
    now = datetime.now(BKK)
    try:
        pcd_data = fetch_json(PCD_URL, version=version, timeout=5)
        reading = station_reading(pcd_data, station_id)
        if not is_old(reading, now):
            return (reading, parse_bkk_stations(pcd_data, station_id, limit=4))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    try:
        reading = model_reading(fetch_json(OPENMETEO_AQ_URL, version=version, timeout=5))
        if not is_old(reading, now):
            return (reading, ())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return (None, ())


def fetch_air(station_id: str, version: str = "0.1.0") -> Reading | None:
    reading, _ = fetch_air_with_stations(station_id, version=version)
    return reading


def _fmt_hhmm(iso_stamp: object) -> str:
    if not isinstance(iso_stamp, str) or not iso_stamp:
        return ""
    try:
        dt = datetime.fromisoformat(iso_stamp)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BKK)
        return dt.astimezone(BKK).strftime("%H:%M")
    except ValueError:
        return ""


def parse_weather_and_trend(wx_data: dict | None, trend_data: dict | None) -> WeatherTrend:
    temp = hum = wind = feels = pressure = cloud = uv = None
    sunrise = sunset = ""
    forecast_days: list[tuple[str, float, float, int | None, float | None]] = []

    if isinstance(wx_data, dict):
        cur = wx_data.get("current") or {}
        temp = _safe_float(cur.get("temperature_2m"))
        feels = _safe_float(cur.get("apparent_temperature"))
        hum = _safe_float(cur.get("relative_humidity_2m"))
        wind = _safe_float(cur.get("wind_speed_10m"))
        pressure = _safe_float(cur.get("pressure_msl"))
        cloud = _safe_float(cur.get("cloud_cover"))
        uv = _safe_float(cur.get("uv_index"))

        daily = wx_data.get("daily") or {}
        sr_list = daily.get("sunrise") or []
        ss_list = daily.get("sunset") or []
        if sr_list:
            sunrise = _fmt_hhmm(sr_list[0])
        if ss_list:
            sunset = _fmt_hhmm(ss_list[0])

        times = daily.get("time") or []
        tmax_l = daily.get("temperature_2m_max") or []
        tmin_l = daily.get("temperature_2m_min") or []
        rain_l = daily.get("precipitation_probability_max") or []
        uv_l = daily.get("uv_index_max") or []
        start_idx = 1 if len(times) > 1 else 0
        for i in range(start_idx, min(len(times), start_idx + 3)):
            tmin = _safe_float(tmin_l[i] if i < len(tmin_l) else None)
            tmax = _safe_float(tmax_l[i] if i < len(tmax_l) else None)
            if tmin is None or tmax is None:
                continue
            rain_val = _safe_float(rain_l[i] if i < len(rain_l) else None)
            rain_pct = int(round(rain_val)) if rain_val is not None else None
            uv_max = _safe_float(uv_l[i] if i < len(uv_l) else None)
            try:
                day_label = datetime.fromisoformat(str(times[i])).strftime("%a %d %b")
            except ValueError:
                day_label = clean_text(times[i])
            forecast_days.append((day_label, tmin, tmax, rain_pct, uv_max))

    past_vals: list[float] = []
    fcst_vals: list[float] = []
    cams_aqi = None
    cams_pm10 = cams_o3 = cams_no2 = None
    if isinstance(trend_data, dict):
        cur_aq = trend_data.get("current") or {}
        aqi_f = _safe_float(cur_aq.get("us_aqi"))
        cams_aqi = int(round(aqi_f)) if aqi_f is not None else None
        cams_pm10 = _safe_float(cur_aq.get("pm10"))
        cams_o3 = _safe_float(cur_aq.get("ozone"))
        cams_no2 = _safe_float(cur_aq.get("nitrogen_dioxide"))

        hourly = trend_data.get("hourly") or {}
        raw_list = hourly.get("pm2_5") or []
        cleaned: list[float] = []
        for item in raw_list:
            val = _safe_float(item)
            if val is not None and val >= 0:
                cleaned.append(val)
        if len(cleaned) > 24:
            past_vals = cleaned[:24]
            fcst_vals = cleaned[24:48]
        else:
            past_vals = cleaned

    return WeatherTrend(
        temperature_c=temp,
        humidity_pct=hum,
        wind_kmh=wind,
        trend_pm25=tuple(past_vals),
        feels_like_c=feels,
        pressure_hpa=pressure,
        cloud_pct=cloud,
        uv_index=uv,
        sunrise=sunrise,
        sunset=sunset,
        forecast_days=tuple(forecast_days),
        trend_past_pm25=tuple(past_vals),
        trend_fcst_pm25=tuple(fcst_vals),
        cams_aqi=cams_aqi,
        cams_pm10=cams_pm10,
        cams_o3=cams_o3,
        cams_no2=cams_no2,
    )


def fetch_weather_and_trend(version: str = "0.1.0") -> WeatherTrend | None:
    wx_data = trend_data = None
    try:
        wx_data = fetch_json(OPENMETEO_WX_URL, version=version, timeout=5)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        trend_data = fetch_json(OPENMETEO_AQ_TREND_URL, version=version, timeout=5)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if wx_data is None and trend_data is None:
        return None
    parsed = parse_weather_and_trend(wx_data, trend_data)
    if parsed.temperature_c is None and not parsed.trend_past_pm25 and parsed.cams_aqi is None:
        return None
    return parsed


# ---------------------------------------------------------------------------
# Obsidian vault (read-only)
# ---------------------------------------------------------------------------

def discover_obsidian_vault() -> str | None:
    cfg_path = os.path.expanduser("~/Library/Application Support/obsidian/obsidian.json")
    try:
        with open(cfg_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return None
    vaults = data.get("vaults") if isinstance(data, dict) else None
    if not isinstance(vaults, dict):
        return None
    first_valid = None
    for info in vaults.values():
        if not isinstance(info, dict):
            continue
        path = info.get("path")
        if isinstance(path, str) and os.path.isdir(path):
            if info.get("open"):
                return path
            if first_valid is None:
                first_valid = path
    return first_valid


def _format_age(mtime: float, now_ts: float) -> str:
    delta = max(0, int(now_ts - mtime))
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    return f"{delta // 86400}d ago"


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            after = text.find("\n", end + 4)
            return text[after + 1:] if after != -1 else ""
    return text


def _extract_excerpt(body: str, max_chars: int = 480) -> str:
    lines: list[str] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("```", "~~~", "![[", "|", "---", "***")):
            continue
        if _METADATA_LINE_RE.match(line) or _DATAVIEW_LINE_RE.match(line):
            continue
        if _BARE_TAGS_RE.match(line):
            continue
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^[-*+]\s+\[[ xX]\]\s+", "", line)
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^>\s*", "", line)
        line = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", line)
        line = re.sub(r"\[\[([^\]]+)\]\]", r"\1", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        line = clean_text(line)
        if _METADATA_LINE_RE.match(line) or _DATAVIEW_LINE_RE.match(line) or _BARE_TAGS_RE.match(line):
            continue
        if len(line) >= 12:
            lines.append(line)
        if sum(len(x) for x in lines) >= max_chars:
            break
    joined = " ".join(lines)
    return joined[:max_chars].strip()


def scan_obsidian_vault(
    vault_path: str | None,
    cycle: int = 0,
    now: datetime | None = None,
    max_files: int = 5000,
) -> ObsidianSummary:
    if not vault_path:
        return ObsidianSummary("", "", 0, (0,) * 7, (), (), "", "", "", status="none")
    if not os.path.isdir(vault_path):
        return ObsidianSummary(
            os.path.basename(vault_path) or vault_path,
            vault_path,
            0,
            (0,) * 7,
            (),
            (),
            "",
            "",
            "",
            status="missing",
        )
    now_dt = now or datetime.now(BKK)
    now_ts = now_dt.timestamp()
    today_str = now_dt.strftime("%Y-%m-%d")
    today_date = now_dt.date()

    activity = [0] * 7
    mod_7d = 0
    mod_30d = 0
    folder_counts: Counter[str] = Counter()
    files: list[tuple[float, str, str]] = []  # (mtime, full_path, stem)
    count = 0

    for root, dirs, filenames in os.walk(vault_path):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        rel = os.path.relpath(root, vault_path)
        top_folder = "(root)" if rel == "." else rel.split(os.sep, 1)[0]
        for name in filenames:
            if name.startswith(".") or not name.lower().endswith(".md"):
                continue
            full = os.path.join(root, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            count += 1
            folder_counts[clean_text(top_folder)] += 1
            file_date = datetime.fromtimestamp(st.st_mtime, tz=BKK).date()
            day_diff = (today_date - file_date).days
            if 0 <= day_diff < 7:
                activity[6 - day_diff] += 1
                mod_7d += 1
            if 0 <= day_diff < 30:
                mod_30d += 1
            stem = name[:-3]
            files.append((st.st_mtime, full, stem))
            if count >= max_files:
                break
        if count >= max_files:
            break

    files.sort(key=lambda item: item[0], reverse=True)
    recent = tuple((clean_text(stem), _format_age(mtime, now_ts)) for mtime, _, stem in files[:10])
    top_folders = tuple(folder_counts.most_common(5))

    # Collect unchecked tasks: prioritize today's daily note, then most recent 20 notes (low disk I/O).
    task_candidates = [f for f in files if today_str in f[2]] + [
        f for f in files if today_str not in f[2]
    ]
    tasks: list[str] = []
    task_re = re.compile(r"^\s*[-*+]\s+\[ \]\s+(.+?)\s*$")
    for _, full, _ in task_candidates[:20]:
        if len(tasks) >= 8:
            break
        try:
            with open(full, "r", encoding="utf-8", errors="replace") as handle:
                raw = handle.read(65536)
        except OSError:
            continue
        body = _strip_frontmatter(raw)
        for line in body.splitlines():
            match = task_re.match(line)
            if not match:
                continue
            item = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", match.group(1))
            item = re.sub(r"\[\[([^\]]+)\]\]", r"\1", item)
            item = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", item)
            item = clean_text(item)
            if item and item not in tasks:
                tasks.append(item)
            if len(tasks) >= 8:
                break

    # Deterministic resurface selection across sorted paths based on cycle.
    resurfaced_title = ""
    resurfaced_age = ""
    resurfaced_excerpt = ""
    if files:
        stable_files = sorted(files, key=lambda item: item[1])
        total = len(stable_files)
        start = (cycle * 7 + now_dt.timetuple().tm_yday) % total
        for offset in range(min(total, 12)):
            mtime, full, stem = stable_files[(start + offset) % total]
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as handle:
                    raw = handle.read(65536)
            except OSError:
                continue
            excerpt = _extract_excerpt(_strip_frontmatter(raw))
            if excerpt:
                resurfaced_title = clean_text(stem)
                resurfaced_age = _format_age(mtime, now_ts)
                resurfaced_excerpt = excerpt
                break
        if not resurfaced_title:
            mtime, _, stem = stable_files[start]
            resurfaced_title = clean_text(stem)
            resurfaced_age = _format_age(mtime, now_ts)

    return ObsidianSummary(
        vault_name=clean_text(os.path.basename(vault_path.rstrip(os.sep)) or vault_path),
        vault_path=vault_path,
        total_notes=count,
        activity_7d=tuple(activity),
        recent_notes=recent,
        tasks=tuple(tasks),
        resurfaced_title=resurfaced_title,
        resurfaced_age=resurfaced_age,
        resurfaced_excerpt=resurfaced_excerpt,
        status="ok",
        modified_7d=mod_7d,
        modified_30d=mod_30d,
        top_folders=top_folders,
    )


# ---------------------------------------------------------------------------
# Data & statistics (FX + World Bank)
# ---------------------------------------------------------------------------

def parse_fx(data: dict) -> FxData:
    rates_by_date = data["rates"]
    if not isinstance(rates_by_date, dict) or not rates_by_date:
        raise ValueError("missing FX rates")
    dates = sorted(rates_by_date.keys())
    latest_date = dates[-1]
    latest = rates_by_date[latest_date]
    usd_thb = float(latest["THB"])
    eur_thb = usd_thb / float(latest["EUR"])
    jpy100_thb = (usd_thb / float(latest["JPY"])) * 100.0
    sgd_thb = usd_thb / float(latest["SGD"])
    for val in (usd_thb, eur_thb, jpy100_thb, sgd_thb):
        if not math.isfinite(val) or val <= 0:
            raise ValueError("invalid FX rate")

    def _series_for(code: str, scale: float) -> list[float]:
        pts: list[float] = []
        for dt in dates:
            row = rates_by_date.get(dt)
            if not isinstance(row, dict) or "THB" not in row:
                continue
            thb = _safe_float(row.get("THB"))
            if thb is None or thb <= 0:
                continue
            if code == "USD":
                pts.append(thb)
            else:
                denom = _safe_float(row.get(code))
                if denom is not None and denom > 0:
                    val = (thb / denom) * scale
                    if math.isfinite(val):
                        pts.append(val)
        return pts[-10:]

    usd_series = tuple(_series_for("USD", 1.0))
    pairs: list[tuple[str, float, float | None, tuple[float, ...]]] = []
    for label, code, scale in FX_PAIR_SPECS:
        pts = _series_for(code, scale)
        if not pts:
            continue
        cur_val = pts[-1]
        pct = ((cur_val - pts[0]) / pts[0] * 100.0) if len(pts) >= 2 and pts[0] > 0 else None
        pairs.append((label, cur_val, pct, tuple(pts)))

    return FxData(
        date=clean_text(latest_date),
        usd_thb=usd_thb,
        eur_thb=eur_thb,
        jpy100_thb=jpy100_thb,
        sgd_thb=sgd_thb,
        usd_thb_series=usd_series,
        pairs=tuple(pairs),
    )


def fetch_fx(version: str = "0.1.0") -> FxData | None:
    start = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
    url = f"{FRANKFURTER_BASE}/{start}..?from=USD&to=THB,EUR,GBP,SGD,AUD,CHF,JPY,KRW,CNY,MYR"
    try:
        return parse_fx(fetch_json(url, version=version, timeout=5))
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def parse_worldbank(data: object, indicator_id: str, label: str, unit: str) -> MacroData:
    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
        raise ValueError("unexpected World Bank response")
    points: list[tuple[str, float]] = []
    for entry in data[1]:
        if not isinstance(entry, dict):
            continue
        raw_val = entry.get("value")
        raw_year = entry.get("date")
        if raw_val is None or raw_year is None:
            continue
        val = float(raw_val)
        if math.isfinite(val):
            points.append((str(raw_year), val))
    if not points:
        raise ValueError("no valid World Bank values")
    points.sort(key=lambda item: item[0])
    latest_year, latest_value = points[-1]
    return MacroData(
        indicator_id=indicator_id,
        label=label,
        unit=unit,
        latest_year=clean_text(latest_year),
        latest_value=latest_value,
        series=tuple(val for _, val in points[-10:]),
    )


def fetch_worldbank(cycle: int = 0, version: str = "0.1.0") -> MacroData | None:
    code, label, unit = WORLDBANK_INDICATORS[cycle % len(WORLDBANK_INDICATORS)]
    url = f"{WORLDBANK_BASE}/{code}?format=json&per_page=12"
    try:
        return parse_worldbank(fetch_json(url, version=version, timeout=6), code, label, unit)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def fetch_worldbank_all(version: str = "0.1.0") -> tuple[MacroData, ...] | None:
    def _one(spec: tuple[str, str, str]) -> MacroData | None:
        code, label, unit = spec
        url = f"{WORLDBANK_BASE}/{code}?format=json&per_page=12"
        try:
            return parse_worldbank(fetch_json(url, version=version, timeout=6), code, label, unit)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    results: dict[str, MacroData] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_one, spec): spec[0] for spec in WORLDBANK_INDICATORS}
        for future in as_completed(futures):
            code = futures[future]
            try:
                val = future.result()
                if val is not None:
                    results[code] = val
            except Exception:
                continue
    ordered = [results[code] for code, _, _ in WORLDBANK_INDICATORS if code in results]
    return tuple(ordered) if ordered else None


# ---------------------------------------------------------------------------
# World research pulse (Wikipedia + Hacker News)
# ---------------------------------------------------------------------------

def parse_wikipedia_featured(data: dict, date_label: str = "") -> WikiFeatured:
    mostread_items: list[tuple[str, int]] = []
    articles = (data.get("mostread") or {}).get("articles") or []
    for art in articles:
        if not isinstance(art, dict):
            continue
        raw_title = str(art.get("title") or "")
        if raw_title == "Main_Page" or raw_title.startswith(WIKI_SKIP_PREFIXES):
            continue
        title = clean_text(art.get("normalizedtitle") or raw_title.replace("_", " "))
        if not title:
            continue
        try:
            views = int(art.get("views") or 0)
        except (ValueError, TypeError):
            views = 0
        if views > 0:
            mostread_items.append((title, views))
        if len(mostread_items) >= 12:
            break

    tfa = data.get("tfa") or {}
    tfa_title = clean_text(tfa.get("normalizedtitle") or str(tfa.get("title") or "").replace("_", " "))
    tfa_extract = clean_text(tfa.get("extract") or "")

    otd_items: list[tuple[int, str]] = []
    for entry in (data.get("onthisday") or [])[:12]:
        if not isinstance(entry, dict):
            continue
        try:
            year = int(entry.get("year"))
        except (ValueError, TypeError):
            continue
        text = clean_text(entry.get("text") or "")
        if text:
            otd_items.append((year, text))

    return WikiFeatured(
        date_label=date_label,
        mostread=tuple(mostread_items),
        tfa_title=tfa_title,
        tfa_extract=tfa_extract,
        onthisday=tuple(otd_items),
    )


def fetch_wikipedia_featured(version: str = "0.1.0") -> WikiFeatured | None:
    now_utc = datetime.now(timezone.utc)
    for days_back in (1, 0):
        target = now_utc - timedelta(days=days_back)
        url = f"{WIKI_FEATURED_BASE}/{target.strftime('%Y/%m/%d')}"
        try:
            data = fetch_json(url, version=version, timeout=6, max_bytes=2_000_000)
            parsed = parse_wikipedia_featured(data, date_label=target.strftime("%d %b"))
            if parsed.mostread or parsed.tfa_title:
                return parsed
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def parse_hn_item(data: object) -> tuple[str, int, int] | None:
    if not isinstance(data, dict):
        return None
    if data.get("deleted") or data.get("dead") or data.get("type") not in (None, "story"):
        return None
    title = clean_text(data.get("title") or "")
    if not title:
        return None
    try:
        score = int(data.get("score") or 0)
    except (ValueError, TypeError):
        score = 0
    try:
        comments = int(data.get("descendants") or 0)
    except (ValueError, TypeError):
        comments = 0
    return (title, score, comments)


def fetch_hn_top(version: str = "0.1.0", limit: int = 10) -> tuple[tuple[str, int, int], ...] | None:
    try:
        ids = fetch_json(HN_TOP_URL, version=version, timeout=5)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(ids, list) or not ids:
        return None
    target_ids = [int(i) for i in ids[: limit + 4] if isinstance(i, int)]
    results: dict[int, tuple[str, int, int]] = {}
    with ThreadPoolExecutor(max_workers=min(10, max(1, len(target_ids)))) as pool:
        futures = {
            pool.submit(fetch_json, HN_ITEM_URL.format(id=item_id), version, 4, 200_000): item_id
            for item_id in target_ids[:limit]
        }
        for future in as_completed(futures):
            item_id = futures[future]
            try:
                parsed = parse_hn_item(future.result())
                if parsed:
                    results[item_id] = parsed
            except Exception:
                continue
    ordered = [results[i] for i in target_ids[:limit] if i in results]
    return tuple(ordered) if ordered else None


# ---------------------------------------------------------------------------
# Network, egress & local node
# ---------------------------------------------------------------------------

def parse_egress_ipsb(data: dict) -> EgressInfo:
    ip = clean_text(data.get("ip") or "")
    if not ip:
        raise ValueError("missing IP")
    raw_asn = data.get("asn")
    asn = f"AS{raw_asn}" if raw_asn is not None and str(raw_asn).strip() else ""
    org = clean_text(data.get("asn_organization") or data.get("organization") or data.get("isp") or "")
    city = clean_text(data.get("city") or "")
    country = clean_text(data.get("country_code") or data.get("country") or "")
    return EgressInfo(ip=ip, asn=asn, org=org, city=city, country=country, source="api.ip.sb")


def parse_egress_ipinfo(data: dict) -> EgressInfo:
    ip = clean_text(data.get("ip") or "")
    if not ip:
        raise ValueError("missing IP")
    org_full = clean_text(data.get("org") or "")
    asn = ""
    org = org_full
    match = re.match(r"^(AS\d+)\s+(.*)$", org_full)
    if match:
        asn, org = match.group(1), match.group(2)
    city = clean_text(data.get("city") or "")
    country = clean_text(data.get("country") or "")
    return EgressInfo(ip=ip, asn=asn, org=org, city=city, country=country, source="ipinfo.io")


def fetch_egress(version: str = "0.1.0") -> EgressInfo | None:
    for url, parser in ((IPSB_URL, parse_egress_ipsb), (IPINFO_URL, parse_egress_ipinfo)):
        try:
            return parser(fetch_json(url, version=version, timeout=5, max_bytes=200_000))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def _tcp_latency_ms(host: str, port: int = 443, timeout: float = 1.5) -> int | None:
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return max(1, int(round((time.monotonic() - start) * 1000)))
    except OSError:
        return None


def _parse_lsof_tcp(output: str) -> tuple[int, int, tuple[str, ...]]:
    listen = 0
    estab = 0
    ports: set[int] = set()
    for line in output.splitlines():
        if "(LISTEN)" in line:
            listen += 1
            m_port = re.search(r":(\d+)\s+\(LISTEN\)", line)
            if m_port:
                ports.add(int(m_port.group(1)))
        elif "(ESTABLISHED)" in line:
            estab += 1
    top_ports = tuple(f":{p}" for p in sorted(ports)[:6])
    return (listen, estab, top_ports)


def _parse_netstat_tcp(output: str) -> tuple[int, int, tuple[str, ...]]:
    listen = 0
    estab = 0
    ports: set[int] = set()
    for line in output.splitlines():
        if not line.startswith(("tcp4", "tcp6", "tcp ")):
            continue
        if "LISTEN" in line:
            listen += 1
            parts = line.split()
            if len(parts) >= 4:
                local_addr = parts[3]
                m_port = re.search(r"\.(\d+)$", local_addr)
                if m_port:
                    ports.add(int(m_port.group(1)))
        elif "ESTABLISHED" in line:
            estab += 1
    top_ports = tuple(f":{p}" for p in sorted(ports)[:6])
    return (listen, estab, top_ports)


def check_network_local() -> NetworkLocal:
    iface = "unknown"
    gateway = "unknown"
    local_ip = ""
    dns_servers: list[str] = []
    try:
        res = subprocess.run(
            ["/sbin/route", "-n", "get", "default"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        if res.returncode == 0:
            m_if = re.search(r"^\s*interface:\s*(\S+)", res.stdout, re.M)
            m_gw = re.search(r"^\s*gateway:\s*(\S+)", res.stdout, re.M)
            if m_if:
                iface = clean_text(m_if.group(1))
            if m_gw:
                gateway = clean_text(m_gw.group(1))
    except (OSError, subprocess.TimeoutExpired):
        pass

    if iface not in ("", "unknown"):
        try:
            res = subprocess.run(
                ["/usr/sbin/ipconfig", "getifaddr", iface],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=1.5,
            )
            if res.returncode == 0:
                local_ip = clean_text(res.stdout)
        except (OSError, subprocess.TimeoutExpired):
            pass

    try:
        res = subprocess.run(
            ["/usr/sbin/scutil", "--dns"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        if res.returncode == 0:
            for m_ns in re.finditer(r"nameserver\[\d+\]\s*:\s*(\S+)", res.stdout):
                ns = clean_text(m_ns.group(1))
                if ns and ns not in dns_servers:
                    dns_servers.append(ns)
                if len(dns_servers) >= 3:
                    break
    except (OSError, subprocess.TimeoutExpired):
        pass

    dns = dns_servers[0] if dns_servers else "unknown"
    # Only flag VPN when default route actually traverses a tunnel interface.
    vpn_active = iface.startswith(("utun", "ppp", "ipsec"))
    lat_1111 = _tcp_latency_ms("1.1.1.1", 443, 1.5)
    lat_8888 = _tcp_latency_ms("8.8.8.8", 443, 1.5)
    lat_9999 = _tcp_latency_ms("9.9.9.9", 443, 1.5)

    tcp_listen = tcp_estab = None
    listen_ports: tuple[str, ...] = ()
    try:
        res = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-iTCP"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        if res.returncode == 0 and res.stdout:
            tcp_listen, tcp_estab, listen_ports = _parse_lsof_tcp(res.stdout)
    except (OSError, subprocess.TimeoutExpired):
        pass

    return NetworkLocal(
        interface=iface,
        gateway=gateway,
        dns=dns,
        vpn_active=vpn_active,
        lat_1111_ms=lat_1111,
        lat_8888_ms=lat_8888,
        local_ip=local_ip,
        dns_servers=tuple(dns_servers),
        lat_9999_ms=lat_9999,
        tcp_listen=tcp_listen,
        tcp_estab=tcp_estab,
        listen_ports=listen_ports,
    )


def gateway_status() -> str:
    service = f"gui/{os.getuid()}/ai.hermes.gateway"
    try:
        result = subprocess.run(
            ["/bin/launchctl", "print", service],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
        )
        if result.returncode != 0:
            return "Local gateway status unavailable"
        if re.search(r"^\s*state\s*=\s*running\s*$", result.stdout, re.M):
            return "Local gateway running"
        if re.search(r"^\s*state\s*=", result.stdout, re.M):
            return "Local gateway not running"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "Local gateway status unavailable"


def _parse_uptime(output: str) -> str:
    match = re.search(r"\bup\s+([^,]+(?:,\s*\d+:\d+|\s+\w+)?)", output)
    if match:
        text = clean_text(match.group(1))
        text = re.sub(r",\s*\d+\s+users?.*$", "", text)
        return text.replace(" days", "d").replace(" day", "d").replace(" hrs", "h").replace(" mins", "m")
    return "unknown"


def _mem_summary() -> str:
    try:
        total_res = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "hw.memsize"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        vm_res = subprocess.run(
            ["/usr/bin/vm_stat"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        if total_res.returncode == 0 and vm_res.returncode == 0:
            total_bytes = int(total_res.stdout.strip())
            m_page = re.search(r"page size of (\d+) bytes", vm_res.stdout)
            page_size = int(m_page.group(1)) if m_page else 16384
            pages = {}
            for line in vm_res.stdout.splitlines():
                m = re.match(r"^([^:]+):\s+(\d+)\.", line)
                if m:
                    pages[m.group(1).strip()] = int(m.group(2))
            used_pages = (
                pages.get("Pages active", 0)
                + pages.get("Pages wired down", 0)
                + pages.get("Pages occupied by compressor", 0)
            )
            used_gb = (used_pages * page_size) / (1024 ** 3)
            total_gb = total_bytes / (1024 ** 3)
            pct = int(round((used_gb / total_gb) * 100)) if total_gb > 0 else 0
            return f"{used_gb:.1f}/{total_gb:.0f}G ({pct}%)"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return "unavailable"


def _get_os_info() -> str:
    global _OS_INFO_CACHE
    if _OS_INFO_CACHE is not None:
        return _OS_INFO_CACHE
    cpus = os.cpu_count() or 0
    ver = platform.mac_ver()[0]
    arch = os.uname().machine
    os_part = f"macOS {ver}" if ver else platform.system()
    cpu_part = f"{cpus}c" if cpus else ""
    _OS_INFO_CACHE = " · ".join(x for x in (os_part, arch, cpu_part) if x)
    return _OS_INFO_CACHE


def _power_summary() -> str:
    try:
        res = subprocess.run(
            ["/usr/bin/pmset", "-g", "batt"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=1.5,
        )
        if res.returncode != 0:
            return ""
        src_match = re.search(r"drawing from '([^']+)'", res.stdout)
        src = src_match.group(1) if src_match else ""
        pct_match = re.search(r"(\d+)%;\s*([^;]+)(?:;\s*([^\n]+?)\s*present)?", res.stdout)
        if pct_match:
            pct = pct_match.group(1)
            state = clean_text(pct_match.group(2))
            rem = clean_text(pct_match.group(3) or "")
            if src and "AC" in src:
                return f"AC Power · {pct}% {state}"
            if rem and "0:00" not in rem and "no estimate" not in rem:
                return f"{src or 'Battery'} · {pct}% ({rem})"
            return f"{src or 'Battery'} · {pct}% {state}"
        return clean_text(src)
    except (OSError, subprocess.TimeoutExpired):
        return ""


def check_host_local() -> HostLocal:
    try:
        load = os.getloadavg()
    except OSError:
        load = (0.0, 0.0, 0.0)
    up_str = "unknown"
    try:
        res = subprocess.run(
            ["/usr/bin/uptime"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        if res.returncode == 0:
            up_str = _parse_uptime(res.stdout)
    except (OSError, subprocess.TimeoutExpired):
        pass
    disk_pct = disk_free_gb = None
    try:
        usage = shutil.disk_usage("/")
        if usage.total > 0:
            disk_pct = int(round(((usage.total - usage.free) / usage.total) * 100))
            disk_free_gb = usage.free / (1024 ** 3)
    except OSError:
        pass
    return HostLocal(
        load=(float(load[0]), float(load[1]), float(load[2])),
        uptime=up_str,
        disk_used_pct=disk_pct,
        disk_free_gb=disk_free_gb,
        mem_summary=_mem_summary(),
        cpu_count=os.cpu_count() or 0,
        os_info=_get_os_info(),
        power_summary=_power_summary(),
    )
