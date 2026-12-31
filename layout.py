#!/usr/bin/env python3
"""Responsive, curses-free 6-panel layout engine for sOSINT."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
from typing import Generic, TypeVar
import unicodedata
from zoneinfo import ZoneInfo

from feeds import (
    BKK,
    KNOWLEDGE_CARDS,
    EgressInfo,
    FxData,
    HermesStatus,
    HostLocal,
    MacroData,
    NetworkLocal,
    ObsidianSummary,
    Reading,
    WeatherTrend,
    WikiFeatured,
    clean_text,
    is_old,
)

SPARK_BLOCKS = "▁▂▃▄▅▆▇█"
HIDDEN_TEXT = "[hidden]"
try:
    TZ_TYO = ZoneInfo("Asia/Tokyo")
    TZ_NYC = ZoneInfo("America/New_York")
except (KeyError, OSError, ValueError):
    TZ_TYO = timezone(timedelta(hours=9))
    TZ_NYC = timezone(timedelta(hours=-5))

# Styled span: (text, style_key) where style_key in {"dim", "border", "title", "ok", "warn", "muted", "spark"}
Span = tuple[str, str]
StyledLine = list[Span]
T = TypeVar("T")


@dataclass
class PanelState(Generic[T]):
    data: T | None = None
    updated_at: datetime | None = None
    failed: bool = False
    checking: bool = True


@dataclass
class WatchboardState:
    version: str
    station_id: str
    now: datetime
    cycle: int = 0
    syncing: bool = False
    hidden: bool = False
    next_sync: datetime | None = None
    air: PanelState[Reading] = field(default_factory=PanelState)
    air_stations: tuple[tuple[str, str, float], ...] = ()
    weather: PanelState[WeatherTrend] = field(default_factory=PanelState)
    obsidian: PanelState[ObsidianSummary] = field(default_factory=PanelState)
    fx: PanelState[FxData] = field(default_factory=PanelState)
    macro: PanelState[tuple[MacroData, ...]] = field(default_factory=PanelState)
    wiki: PanelState[WikiFeatured] = field(default_factory=PanelState)
    hn: PanelState[tuple[tuple[str, int, int], ...]] = field(default_factory=PanelState)
    egress: PanelState[EgressInfo] = field(default_factory=PanelState)
    net_local: PanelState[NetworkLocal] = field(default_factory=PanelState)
    hermes: PanelState[HermesStatus] = field(default_factory=PanelState)
    host: PanelState[HostLocal] = field(default_factory=PanelState)


# ---------------------------------------------------------------------------
# Unicode-safe display width helpers
# ---------------------------------------------------------------------------

def char_width(ch: str) -> int:
    cat = unicodedata.category(ch)
    if cat.startswith("C"):
        return 0
    if unicodedata.combining(ch) or cat.startswith("M"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


def truncate_width(text: str, max_w: int, ellipsis: bool = True) -> str:
    if max_w <= 0:
        return ""
    if display_width(text) <= max_w:
        return text
    target = max_w - 1 if (ellipsis and max_w >= 2) else max_w
    out: list[str] = []
    width = 0
    for ch in text:
        cw = char_width(ch)
        if width + cw > target:
            break
        out.append(ch)
        width += cw
    if ellipsis and max_w >= 2:
        out.append("…")
    return "".join(out)


def pad_width(text: str, target_w: int) -> str:
    clipped = truncate_width(text, target_w, ellipsis=True)
    gap = max(0, target_w - display_width(clipped))
    return clipped + (" " * gap)


def wrap_width(text: str, max_w: int, max_lines: int) -> list[str]:
    if max_w <= 0 or max_lines <= 0:
        return []
    cleaned = clean_text(text)
    if not cleaned:
        return []
    words = cleaned.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            if display_width(word) <= max_w:
                current = word
            else:
                lines.append(truncate_width(word, max_w, ellipsis=True))
                if len(lines) >= max_lines:
                    return lines
        else:
            candidate = current + " " + word
            if display_width(candidate) <= max_w:
                current = candidate
            else:
                lines.append(current)
                if len(lines) >= max_lines:
                    return lines
                if display_width(word) <= max_w:
                    current = word
                else:
                    current = truncate_width(word, max_w, ellipsis=False)
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def sparkline(values: tuple[float, ...] | list[float], width: int | None = None) -> str:
    nums = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not nums:
        return ""
    if width is not None and width > 0 and len(nums) > width:
        nums = nums[-width:]
    lo, hi = min(nums), max(nums)
    if hi - lo <= 1e-12:
        return SPARK_BLOCKS[3] * len(nums)
    out = []
    for val in nums:
        idx = int(round(((val - lo) / (hi - lo)) * (len(SPARK_BLOCKS) - 1)))
        idx = max(0, min(len(SPARK_BLOCKS) - 1, idx))
        out.append(SPARK_BLOCKS[idx])
    return "".join(out)


def fmt_count(num: int) -> str:
    if num >= 1_000_000:
        return f"{num / 1_000_000:.1f}M"
    if num >= 1_000:
        return f"{num / 1_000:.0f}k" if num >= 10_000 else f"{num / 1_000:.1f}k"
    return str(num)


def _line(text: str, style: str = "dim") -> StyledLine:
    return [(text, style)]


def _truncate_spans(spans: StyledLine, max_w: int, pad: bool = True) -> StyledLine:
    out: StyledLine = []
    used = 0
    for text, style in spans:
        remaining = max_w - used
        if remaining <= 0:
            break
        w = display_width(text)
        if w <= remaining:
            if text:
                out.append((text, style))
                used += w
        else:
            part = truncate_width(text, remaining, ellipsis=True)
            if part:
                out.append((part, style))
                used += display_width(part)
            break
    if pad and used < max_w:
        out.append((" " * (max_w - used), "dim"))
    return out


def _render_box(
    title: str,
    status_tag: str,
    status_style: str,
    content: list[StyledLine],
    width: int,
    height: int,
) -> list[StyledLine]:
    if width < 8 or height < 3:
        return [_line(pad_width(title, width), "title")]
    inner_w = width - 2
    inner_h = height - 2
    content_w = max(1, inner_w - 2)
    title_clean = truncate_width(clean_text(title), max(1, inner_w - 4), ellipsis=False)
    tag_part = f" {status_tag} " if status_tag else ""
    left_seg = f"─ {title_clean} "
    used = display_width(left_seg) + display_width(tag_part)
    if used >= inner_w:
        tag_part = ""
        left_seg = f"─ {truncate_width(title_clean, max(1, inner_w - 3), ellipsis=False)} "
        used = display_width(left_seg)
    fill_len = max(0, inner_w - used)
    top: StyledLine = [("┌", "border"), ("─ ", "border"), (title_clean, "title"), (" ", "border")]
    if fill_len > 0:
        top.append(("─" * fill_len, "border"))
    if tag_part:
        top.append((tag_part, status_style))
    top.append(("┐", "border"))

    rows: list[StyledLine] = [_truncate_spans(top, width, pad=False)]
    for idx in range(inner_h):
        if idx < len(content):
            body = _truncate_spans(content[idx], content_w, pad=True)
        else:
            body = [(" " * content_w, "dim")]
        row: StyledLine = [("│ ", "border")] + body + [(" │", "border")]
        rows.append(row)
    rows.append([("└" + "─" * inner_w + "┘", "border")])
    return rows


def _panel_tag(states: list[PanelState]) -> tuple[str, str]:
    if all(s.data is None and s.checking for s in states):
        return ("SYNCING", "muted")
    if any(s.failed and s.data is not None for s in states):
        return ("STALE", "warn")
    if all(s.data is None and s.failed for s in states):
        return ("UNAVAIL", "warn")
    return ("", "border")


# ---------------------------------------------------------------------------
# Individual panel builders (content_w is exact usable width inside │ ... │)
# ---------------------------------------------------------------------------

def _build_air_panel(state: WatchboardState, content_w: int, content_h: int) -> tuple[str, str, str, list[StyledLine]]:
    air = state.air
    wx = state.weather
    reading: Reading | None = air.data if isinstance(air.data, Reading) else None
    wdata: WeatherTrend | None = wx.data if isinstance(wx.data, WeatherTrend) else None
    lines: list[StyledLine] = []

    tag = ""
    tag_style = "border"
    if reading is not None:
        stale = air.failed or is_old(reading, state.now)
        if stale:
            tag, tag_style = "STALE", "warn"
        elif wx.failed and wdata is not None:
            tag, tag_style = "STALE", "warn"
        val_str = f"{reading.value:g} µg/m³"
        line1: StyledLine = [("PM2.5   ", "muted"), (val_str, "warn" if stale else "ok")]
        if stale:
            line1.append((" · STALE", "warn"))
        line1.append(("   ", "dim"))
        line1.append((f"Reading {reading.timestamp:%d %b %H:%M} ICT", "muted"))
        lines.append(line1)
        lines.append([("Source  ", "muted"), (clean_text(reading.source), "dim")])
    else:
        if air.failed:
            tag, tag_style = "UNAVAIL", "warn"
            lines.append([("PM2.5   ", "muted"), ("Unavailable", "warn")])
        else:
            tag, tag_style = "SYNCING", "muted"
            lines.append([("PM2.5   ", "muted"), ("Checking…", "muted")])
        lines.append(_line(""))

    if wdata is not None:
        past_series = wdata.trend_past_pm25
        fcst_series = wdata.trend_fcst_pm25
        sp_w = min(24, max(8, content_w - 36))
        if past_series and len(lines) < content_h:
            lo, hi = min(past_series), max(past_series)
            lines.append([
                ("24h -   ", "muted"),
                (sparkline(past_series, width=sp_w), "spark"),
                (f"  {lo:g}–{hi:g} µg/m³ (CAMS past)", "muted"),
            ])
        if fcst_series and len(lines) < content_h:
            lo, hi = min(fcst_series), max(fcst_series)
            lines.append([
                ("24h +   ", "muted"),
                (sparkline(fcst_series, width=sp_w), "spark"),
                (f"  {lo:g}–{hi:g} µg/m³ (CAMS fcst)", "muted"),
            ])
        cams_parts = []
        if wdata.cams_aqi is not None:
            cams_parts.append(f"US AQI {wdata.cams_aqi}")
        if wdata.cams_pm10 is not None:
            cams_parts.append(f"PM10 {wdata.cams_pm10:g}")
        if wdata.cams_o3 is not None:
            cams_parts.append(f"O₃ {wdata.cams_o3:g}")
        if wdata.cams_no2 is not None:
            cams_parts.append(f"NO₂ {wdata.cams_no2:g}")
        if cams_parts and len(lines) < content_h:
            lines.append([("CAMS    ", "muted"), (" · ".join(cams_parts) + " (model est)", "dim")])

        if len(lines) < content_h:
            lines.append(_line("─" * min(content_w, max(12, content_w)), "border"))

        wx_parts = []
        if wdata.temperature_c is not None:
            t_txt = f"{wdata.temperature_c:.1f}°C"
            if wdata.feels_like_c is not None:
                t_txt += f" (feels {wdata.feels_like_c:.1f})"
            wx_parts.append(t_txt)
        if wdata.humidity_pct is not None:
            wx_parts.append(f"RH {wdata.humidity_pct:.0f}%")
        if wdata.wind_kmh is not None:
            wx_parts.append(f"Wind {wdata.wind_kmh:.0f} km/h")
        if wx_parts and len(lines) < content_h:
            lines.append([("WEATHER ", "muted"), (" · ".join(wx_parts), "dim")])

        wx2_parts = []
        if wdata.pressure_hpa is not None:
            wx2_parts.append(f"{wdata.pressure_hpa:.0f} hPa")
        if wdata.cloud_pct is not None:
            wx2_parts.append(f"Cloud {wdata.cloud_pct:.0f}%")
        if wdata.uv_index is not None:
            wx2_parts.append(f"UV {wdata.uv_index:.1f}")
        if wdata.sunrise or wdata.sunset:
            wx2_parts.append(f"Sun {wdata.sunrise or '?'}–{wdata.sunset or '?'} ICT")
        if wx2_parts and len(lines) < content_h:
            lines.append([("        ", "dim"), (" · ".join(wx2_parts), "muted")])

        if wdata.forecast_days and len(lines) + 2 <= content_h:
            lines.append(_line(""))
            lines.append(_line("FORECAST (Open-Meteo Bangkok)", "muted"))
            for day_label, tmin, tmax, rain_pct, uv_max in wdata.forecast_days:
                if len(lines) >= content_h:
                    break
                rain_s = f"rain {rain_pct:>2}%" if rain_pct is not None else "rain n/a"
                uv_s = f"UV {uv_max:.0f}" if uv_max is not None else ""
                row_txt = f"  {day_label:<10}  {tmin:.0f}–{tmax:.0f}°C · {rain_s}"
                if uv_s:
                    row_txt += f" · {uv_s}"
                lines.append(_line(row_txt, "dim"))
    elif wx.checking and len(lines) < content_h:
        lines.append([("ENV     ", "muted"), ("Checking weather & trend…", "muted")])
    elif wx.failed and len(lines) < content_h:
        lines.append([("ENV     ", "muted"), ("Weather / trend unavailable", "muted")])

    if state.air_stations and len(lines) + 2 <= content_h:
        lines.append(_line(""))
        lines.append(_line("NEARBY STATIONS (Air4Thai)", "muted"))
        for sid, area, pm_val in state.air_stations:
            if len(lines) >= content_h:
                break
            label = pad_width(f"{sid} {area}", max(12, content_w - 16))
            lines.append([("  ", "dim"), (label, "dim"), (f" {pm_val:>5.1f} µg/m³", "ok")])

    if air.updated_at and len(lines) < content_h:
        lines.append(_line(""))
    if air.updated_at and len(lines) < content_h:
        lines.append(_line(f"Synced {air.updated_at:%H:%M} ICT · Station {state.station_id} preferred", "muted"))

    return ("BANGKOK AIR & ENV", tag, tag_style, lines)


def _build_obsidian_panel(state: WatchboardState, content_w: int, content_h: int) -> tuple[str, str, str, list[StyledLine]]:
    obs = state.obsidian
    data: ObsidianSummary | None = obs.data if isinstance(obs.data, ObsidianSummary) else None
    lines: list[StyledLine] = []
    if data is None:
        tag, style = ("SYNCING", "muted") if obs.checking else ("UNAVAIL", "warn")
        lines.append(_line("Scanning local vault…" if obs.checking else "Vault status unavailable", "muted"))
        return ("OBSIDIAN VAULT · READ-ONLY", tag, style, lines)

    if data.status == "disabled":
        lines.append(_line("Disabled via --no-vault", "muted"))
        lines.append(_line("Pass --vault <path> to enable read-only view.", "muted"))
        return ("OBSIDIAN VAULT · READ-ONLY", "OFF", "muted", lines)
    if data.status == "none":
        lines.append(_line("No Obsidian vault found automatically.", "muted"))
        lines.append(_line("Run with --vault /path/to/vault (read-only).", "muted"))
        return ("OBSIDIAN VAULT · READ-ONLY", "NONE", "muted", lines)
    if data.status == "missing":
        missing_name = HIDDEN_TEXT if state.hidden else data.vault_name
        lines.append(_line(f"Vault directory not found: {missing_name}", "warn"))
        return ("OBSIDIAN VAULT · READ-ONLY", "MISSING", "warn", lines)

    sp = sparkline(data.activity_7d, width=7)
    mod_meta = ""
    if data.modified_7d or data.modified_30d:
        mod_meta = f" · 7d:{data.modified_7d} 30d:{data.modified_30d}"
    vault_label = HIDDEN_TEXT if state.hidden else data.vault_name
    lines.append([
        ("Vault   ", "muted"),
        (f"{vault_label} · {data.total_notes} notes", "dim"),
        (" · ", "muted"),
        (sp, "spark"),
        (mod_meta, "muted"),
    ])

    if data.top_folders and len(lines) < content_h:
        if state.hidden:
            lines.append([("Folders ", "muted"), (HIDDEN_TEXT, "muted")])
        else:
            f_txt = " · ".join(f"{name}({cnt})" for name, cnt in data.top_folders)
            lines.append([("Folders ", "muted"), (f_txt, "dim")])

    if data.tasks and len(lines) < content_h:
        if state.hidden:
            lines.append([("Tasks   ", "muted"), (HIDDEN_TEXT, "muted")])
        else:
            max_tasks = 2 if content_h <= 10 else 4
            lines.append([("Tasks   ", "muted"), (f"[ ] {data.tasks[0]}", "dim")])
            for task in data.tasks[1:max_tasks]:
                if len(lines) >= content_h:
                    break
                lines.append([("        ", "dim"), (f"[ ] {task}", "dim")])
    elif len(lines) < content_h:
        lines.append([("Tasks   ", "muted"), ("No open checkboxes in recent notes", "muted")])

    if data.resurfaced_title and len(lines) + 2 <= content_h:
        lines.append(_line(""))
        if state.hidden:
            lines.append([("Note    ", "muted"), (HIDDEN_TEXT, "muted")])
        else:
            lines.append([
                ("Note    ", "muted"),
                (data.resurfaced_title, "title"),
                (f"  ({data.resurfaced_age})", "muted"),
            ])
            remaining = content_h - len(lines)
            recent_reserve = min(len(data.recent_notes), 7) + 2 if remaining >= 8 else (
                min(len(data.recent_notes), 3) + 2 if remaining >= 5 else 0
            )
            excerpt_lines = max(1, min(6, remaining - recent_reserve))
            for wrapped in wrap_width(data.resurfaced_excerpt, max(12, content_w - 8), excerpt_lines):
                if len(lines) >= content_h:
                    break
                lines.append([("        ", "dim"), (wrapped, "dim")])

    if data.recent_notes and len(lines) + 2 <= content_h:
        lines.append(_line(""))
        lines.append(_line("RECENTLY MODIFIED", "muted"))
        if state.hidden:
            lines.append([("  ", "dim"), (HIDDEN_TEXT, "muted")])
        else:
            for title, age in data.recent_notes:
                if len(lines) >= content_h:
                    break
                age_col = f"  {age}"
                t_w = max(8, content_w - 2 - display_width(age_col))
                lines.append([("  ", "dim"), (pad_width(title, t_w), "dim"), (age_col, "muted")])

    if obs.failed:
        return ("OBSIDIAN VAULT · READ-ONLY", "STALE", "warn", lines)
    if state.hidden:
        return ("OBSIDIAN VAULT · READ-ONLY", "HIDDEN", "muted", lines)
    return ("OBSIDIAN VAULT · READ-ONLY", "", "border", lines)


def _format_fx_cell(label: str, rate: float, pct: float | None, series: tuple[float, ...], cell_w: int) -> StyledLine:
    pct_s = f"{pct:+5.1f}%" if pct is not None else "   —  "
    pct_style = "muted" if pct is None else ("ok" if pct >= 0 else "warn")
    prefix = f"{label:<8} {rate:>6.2f} "
    sp_w = max(0, min(10, cell_w - display_width(prefix) - display_width(pct_s) - 1))
    spans: StyledLine = [
        (f"{label:<8} ", "muted"),
        (f"{rate:>6.2f} ", "dim"),
        (pct_s, pct_style),
    ]
    if sp_w >= 4 and series:
        spans.append((" ", "dim"))
        spans.append((sparkline(series, width=sp_w), "spark"))
    return _truncate_spans(spans, cell_w, pad=True)


def _build_stats_panel(state: WatchboardState, content_w: int, content_h: int) -> tuple[str, str, str, list[StyledLine]]:
    fx_st, macro_st = state.fx, state.macro
    fx: FxData | None = fx_st.data if isinstance(fx_st.data, FxData) else None
    macros: list[MacroData] = list(macro_st.data) if isinstance(macro_st.data, (list, tuple)) else []
    tag, tag_style = _panel_tag([fx_st, macro_st])
    lines: list[StyledLine] = []

    if fx is not None:
        lines.append([("FX vs THB  ", "muted"), (f"ECB ref {fx.date} · 10d change (Frankfurter)", "muted")])
        pairs = fx.pairs
        if content_w >= 68 and len(pairs) >= 4:
            gap = 3
            col_w = (content_w - gap) // 2
            half = (len(pairs) + 1) // 2
            for idx in range(half):
                if len(lines) >= content_h:
                    break
                left = _format_fx_cell(*pairs[idx], cell_w=col_w)
                if idx + half < len(pairs):
                    right = _format_fx_cell(*pairs[idx + half], cell_w=col_w)
                    lines.append(left + [(" " * gap, "dim")] + right)
                else:
                    lines.append(left)
        else:
            for item in pairs[:6]:
                if len(lines) >= content_h:
                    break
                lines.append(_format_fx_cell(*item, cell_w=content_w))
    else:
        msg = "Fetching FX rates…" if fx_st.checking else "FX rates unavailable"
        lines.append([("FX THB  ", "muted"), (msg, "muted" if fx_st.checking else "warn")])

    if len(lines) + 2 <= content_h:
        lines.append(_line("─" * content_w, "border"))
        lines.append(_line("THAILAND MACRO (World Bank Open Data · 6h cache)", "muted"))

    if macros:
        label_w = min(24, max(16, content_w - 34))
        for m in macros:
            if len(lines) >= content_h:
                break
            val_s = f"{m.latest_value:>6.1f}{m.unit:<1}"
            sp_w = min(14, max(6, content_w - label_w - 19))
            sp = sparkline(m.series, width=sp_w)
            lines.append([
                ("  ", "dim"),
                (pad_width(m.label, label_w), "dim"),
                (f" {val_s} ", "ok"),
                (f"({m.latest_year})  ", "muted"),
                (sp, "spark"),
            ])
    elif len(lines) < content_h:
        msg = "Fetching World Bank indicators…" if macro_st.checking else "Macro indicators unavailable"
        lines.append([("  ", "dim"), (msg, "muted" if macro_st.checking else "warn")])

    return ("DATA & STATISTICS", tag, tag_style, lines)


def _build_pulse_panel(state: WatchboardState, content_w: int, content_h: int) -> tuple[str, str, str, list[StyledLine]]:
    wiki_st, hn_st = state.wiki, state.hn
    wiki: WikiFeatured | None = wiki_st.data if isinstance(wiki_st.data, WikiFeatured) else None
    hn = hn_st.data if isinstance(hn_st.data, tuple) else None
    tag, tag_style = _panel_tag([wiki_st, hn_st])
    lines: list[StyledLine] = []

    show_headers = content_h >= 10
    reserve_sep = 1 + (2 if show_headers else 0)
    usable = max(2, content_h - reserve_sep)
    wiki_budget = max(1, (usable + 1) // 2)
    if wiki is not None and wiki.mostread:
        wiki_budget = min(wiki_budget, len(wiki.mostread))
    hn_budget = max(1, usable - wiki_budget)

    if show_headers:
        w_date = f" ({wiki.date_label})" if wiki and wiki.date_label else ""
        lines.append(_line(f"WIKIPEDIA MOST-READ{w_date}", "muted"))

    if wiki is not None and wiki.mostread:
        for title, views in wiki.mostread[:wiki_budget]:
            v_str = f"{fmt_count(views):>5}"
            t_w = max(8, content_w - 14)
            lines.append([("[WIKI] ", "title"), (v_str + "  ", "muted"), (pad_width(title, t_w), "dim")])
    else:
        msg = "Fetching Wikipedia most-read…" if wiki_st.checking else "Wikipedia most-read unavailable"
        lines.append([("[WIKI] ", "title"), (msg, "muted" if wiki_st.checking else "warn")])

    if len(lines) < content_h:
        lines.append(_line("─" * content_w, "border"))
    if show_headers and len(lines) < content_h:
        lines.append(_line("HACKER NEWS TOP", "muted"))

    if hn:
        for title, score, comments in hn[:hn_budget]:
            if len(lines) >= content_h:
                break
            meta = f" {score:>4}▲ {comments:>4}c"
            # Prefix "[HN]   " is 7 cols wide; content_w is exact inner drawable width.
            t_w = max(8, content_w - 7 - display_width(meta))
            lines.append([("[HN]   ", "ok"), (pad_width(title, t_w), "dim"), (meta, "muted")])
    elif len(lines) < content_h:
        msg = "Fetching Hacker News top stories…" if hn_st.checking else "Hacker News unavailable"
        lines.append([("[HN]   ", "ok"), (msg, "muted" if hn_st.checking else "warn")])

    return ("WORLD RESEARCH PULSE", tag, tag_style, lines)


def _build_network_node_panel(
    state: WatchboardState,
    content_w: int,
    content_h: int,
) -> tuple[str, str, str, list[StyledLine]]:
    eg_st = state.egress
    eg: EgressInfo | None = eg_st.data if isinstance(eg_st.data, EgressInfo) else None
    nl: NetworkLocal | None = state.net_local.data if isinstance(state.net_local.data, NetworkLocal) else None
    hermes_data = state.hermes.data
    if isinstance(hermes_data, HermesStatus):
        hermes_txt = hermes_data.value
        hermes_style = "ok" if hermes_data is HermesStatus.RUNNING and not state.hermes.failed else "warn"
    elif state.hermes.failed:
        hermes_txt = HermesStatus.UNAVAILABLE.value
        hermes_style = "warn"
    else:
        hermes_txt = "Checking…"
        hermes_style = "muted"
    host: HostLocal | None = state.host.data if isinstance(state.host.data, HostLocal) else None
    tag, tag_style = _panel_tag([eg_st])
    lines: list[StyledLine] = []

    if eg is not None:
        if state.hidden:
            lines.append([("Egress  ", "muted"), (HIDDEN_TEXT, "muted")])
            if any((eg.asn, eg.org, eg.city, eg.country)) and len(lines) < content_h:
                lines.append([("        ", "dim"), (HIDDEN_TEXT, "muted")])
        else:
            org_bits = " · ".join(x for x in (eg.asn, eg.org) if x)
            loc_bits = ", ".join(x for x in (eg.city, eg.country) if x)
            lines.append([("Egress  ", "muted"), (eg.ip, "ok")])
            meta = " · ".join(x for x in (org_bits, loc_bits) if x)
            if meta and len(lines) < content_h:
                lines.append([("        ", "dim"), (meta, "muted")])
    else:
        msg = "Checking egress IP…" if eg_st.checking else "Egress unavailable"
        lines.append([("Egress  ", "muted"), (msg, "muted" if eg_st.checking else "warn")])

    if nl is not None:
        vpn_txt = "VPN: UP" if nl.vpn_active else "direct"
        lip = f" ({nl.local_ip})" if nl.local_ip else ""
        if len(lines) < content_h:
            if state.hidden:
                lines.append([
                    ("Route   ", "muted"),
                    (f"{HIDDEN_TEXT} · gw {HIDDEN_TEXT} · ", "muted"),
                    (vpn_txt, "ok" if nl.vpn_active else "muted"),
                ])
            else:
                lines.append([
                    ("Route   ", "muted"),
                    (f"{nl.interface}{lip} · gw {nl.gateway} · ", "dim"),
                    (vpn_txt, "ok" if nl.vpn_active else "muted"),
                ])
        if len(lines) < content_h:
            if state.hidden:
                lines.append([("DNS     ", "muted"), (HIDDEN_TEXT, "muted")])
            else:
                dns_txt = ", ".join(nl.dns_servers) if nl.dns_servers else nl.dns
                lines.append([("DNS     ", "muted"), (dns_txt, "dim")])
        if len(lines) < content_h:
            p1 = f"{nl.lat_1111_ms}ms" if nl.lat_1111_ms is not None else "n/a"
            p2 = f"{nl.lat_8888_ms}ms" if nl.lat_8888_ms is not None else "n/a"
            p3 = f"{nl.lat_9999_ms}ms" if nl.lat_9999_ms is not None else "n/a"
            lines.append([
                ("Probe   ", "muted"),
                (f"1.1.1.1 {p1} · 8.8.8.8 {p2} · 9.9.9.9 {p3}", "dim"),
            ])
        if nl.tcp_listen is not None and nl.tcp_estab is not None and len(lines) < content_h:
            if state.hidden:
                ports_txt = f"  {HIDDEN_TEXT}" if nl.listen_ports else ""
            else:
                ports_txt = f"  [{', '.join(nl.listen_ports)}]" if nl.listen_ports else ""
            lines.append([
                ("Sockets ", "muted"),
                (f"TCP LISTEN {nl.tcp_listen} · ESTAB {nl.tcp_estab}", "dim"),
                (ports_txt, "muted"),
            ])
    elif len(lines) < content_h:
        lines.append([("Route   ", "muted"), ("Checking local network…", "muted")])

    if len(lines) + 2 <= content_h:
        lines.append(_line("─" * content_w, "border"))

    if len(lines) < content_h:
        lines.append([("HERMES  ", "muted"), (hermes_txt, hermes_style)])
    if len(lines) < content_h:
        checked = f"Checked {state.hermes.updated_at:%H:%M} ICT · " if state.hermes.updated_at else ""
        lines.append([("        ", "dim"), (f"{checked}local service only", "muted")])

    if host is not None and len(lines) < content_h:
        l1, l5, l15 = host.load
        if len(lines) < content_h:
            lines.append([
                ("HOST    ", "muted"),
                (f"load {l1:.2f} {l5:.2f} {l15:.2f} · up {host.uptime}", "dim"),
            ])
        if len(lines) < content_h:
            disk_part = (
                f"disk {host.disk_used_pct}% ({host.disk_free_gb:.0f}G free)"
                if host.disk_used_pct is not None and host.disk_free_gb is not None
                else "disk n/a"
            )
            lines.append([
                ("        ", "dim"),
                (f"mem {host.mem_summary} · {disk_part}", "muted"),
            ])
        if host.power_summary and len(lines) < content_h:
            lines.append([("Power   ", "muted"), (host.power_summary, "dim")])
        if host.os_info and len(lines) < content_h:
            if state.hidden:
                lines.append([("System  ", "muted"), (HIDDEN_TEXT, "muted")])
            else:
                lines.append([("System  ", "muted"), (host.os_info, "muted")])

    if state.hidden and not tag:
        tag, tag_style = "HIDDEN", "muted"
    return ("NETWORK, EGRESS & LOCAL NODE", tag, tag_style, lines)


def _build_knowledge_panel(
    state: WatchboardState,
    content_w: int,
    content_h: int,
) -> tuple[str, str, str, list[StyledLine]]:
    wiki_st = state.wiki
    wiki: WikiFeatured | None = wiki_st.data if isinstance(wiki_st.data, WikiFeatured) else None
    lines: list[StyledLine] = []
    wrap_w = max(12, content_w - 8)

    if wiki is not None and wiki.tfa_title:
        lines.append([("[WIKI]  ", "title"), (wiki.tfa_title, "ok")])
        tfa_max = 6 if content_h >= 16 else (4 if content_h >= 12 else 2)
        for wline in wrap_width(wiki.tfa_extract, wrap_w, tfa_max):
            if len(lines) >= content_h:
                break
            lines.append([("        ", "dim"), (wline, "dim")])
    elif wiki_st.checking:
        lines.append([("[WIKI]  ", "title"), ("Fetching featured article…", "muted")])

    if wiki is not None and wiki.onthisday and len(lines) + 2 <= content_h:
        lines.append(_line(""))
        otd_count = 3 if content_h >= 16 else (2 if content_h >= 12 else 1)
        for idx in range(min(otd_count, len(wiki.onthisday))):
            if len(lines) >= content_h:
                break
            year, text = wiki.onthisday[(state.cycle + idx) % len(wiki.onthisday)]
            otd_lines = wrap_width(f"{year} · {text}", wrap_w, 2)
            for li, extra in enumerate(otd_lines):
                if len(lines) >= content_h:
                    break
                prefix = ("[OTD]   ", "muted") if li == 0 else ("        ", "dim")
                lines.append([prefix, (extra, "dim")])

    if len(lines) + 2 <= content_h:
        lines.append(_line(""))
        n_cards = 2 if content_h - len(lines) >= 5 else 1
        for offset in range(n_cards):
            if len(lines) >= content_h:
                break
            card_title, card_body = KNOWLEDGE_CARDS[(state.cycle + offset) % len(KNOWLEDGE_CARDS)]
            lines.append([("[REF]   ", "title"), (card_title, "ok")])
            rem = max(1, min(3, content_h - len(lines)))
            for wline in wrap_width(card_body, wrap_w, rem):
                if len(lines) >= content_h:
                    break
                lines.append([("        ", "dim"), (wline, "dim")])

    return ("KNOWLEDGE & REFERENCE", "", "border", lines)


PANEL_BUILDERS = (
    ("BANGKOK AIR & ENV", "_build_air_panel", _build_air_panel),
    ("OBSIDIAN VAULT · READ-ONLY", "_build_obsidian_panel", _build_obsidian_panel),
    ("DATA & STATISTICS", "_build_stats_panel", _build_stats_panel),
    ("WORLD RESEARCH PULSE", "_build_pulse_panel", _build_pulse_panel),
    ("NETWORK, EGRESS & LOCAL NODE", "_build_network_node_panel", _build_network_node_panel),
    ("KNOWLEDGE & REFERENCE", "_build_knowledge_panel", _build_knowledge_panel),
)


# ---------------------------------------------------------------------------
# Full grid & plain-text renderers
# ---------------------------------------------------------------------------

def _clocks_text(now: datetime) -> str:
    bkk = now.astimezone(BKK)
    utc = now.astimezone(timezone.utc)
    tyo = now.astimezone(TZ_TYO)
    nyc = now.astimezone(TZ_NYC)
    return (
        f"{bkk:%a %d %b %H:%M} ICT  │  "
        f"{utc:%H:%M} UTC  │  "
        f"{tyo:%H:%M} TYO  │  "
        f"{nyc:%H:%M} NYC"
    )


def _split_heights(total: int, weights: tuple[float, float, float]) -> list[int]:
    if total < 9:
        base = max(3, total // 3)
        return [base, base, max(3, total - 2 * base)]
    h0 = max(3, int(round(total * weights[0])))
    h1 = max(3, int(round(total * weights[1])))
    h2 = total - h0 - h1
    if h2 < 3:
        diff = 3 - h2
        if h0 >= h1 and h0 - diff >= 3:
            h0 -= diff
        elif h1 - diff >= 3:
            h1 -= diff
        h2 = total - h0 - h1
    return [h0, h1, h2]


def render_grid(
    state: WatchboardState,
    rows: int,
    cols: int,
    command: str = "",
) -> list[StyledLine]:
    width = max(1, cols - 1)
    if rows < 3 or width < 10:
        return [_truncate_spans([("sOSINT", "title")], width, pad=False)]

    # Header (2 lines)
    left_hdr = f"sOSINT v{state.version}  /  BANGKOK WATCHBOARD"
    right_hdr = _clocks_text(state.now)
    hdr_gap = width - display_width(left_hdr) - display_width(right_hdr)
    if hdr_gap >= 2:
        hdr_line: StyledLine = [
            (left_hdr, "title"),
            (" " * hdr_gap, "dim"),
            (right_hdr, "muted"),
        ]
    else:
        short_clk = state.now.astimezone(BKK).strftime("%a %d %b %H:%M ICT")
        short_gap = max(1, width - display_width(left_hdr) - display_width(short_clk))
        if display_width(left_hdr) + short_gap + display_width(short_clk) <= width:
            hdr_line = [(left_hdr, "title"), (" " * short_gap, "dim"), (short_clk, "muted")]
        else:
            hdr_line = [(truncate_width(f"{left_hdr} · {short_clk}", width), "title")]
    rule_line: StyledLine = [("─" * width, "border")]

    # Footer (1 line)
    left_ftr = f"> {command}" if command else "/exit  /quit  /refresh  /next  /hidden"
    if state.syncing:
        right_ftr = "syncing…"
    elif state.next_sync is not None:
        right_ftr = f"next sync {state.next_sync:%H:%M} ICT"
    else:
        right_ftr = ""
    if state.hidden:
        right_ftr = f"{HIDDEN_TEXT} · {right_ftr}" if right_ftr else HIDDEN_TEXT
    ftr_gap = width - display_width(left_ftr) - display_width(right_ftr)
    if right_ftr and ftr_gap >= 2:
        ftr_line: StyledLine = [
            (left_ftr, "dim" if command else "muted"),
            (" " * ftr_gap, "dim"),
            (right_ftr, "muted"),
        ]
    else:
        ftr_line = [(truncate_width(left_ftr, width), "dim" if command else "muted")]

    body_rows = rows - 3
    rendered: list[StyledLine] = [_truncate_spans(hdr_line, width), rule_line]

    if width >= 100 and body_rows >= 18:
        gutter = 1
        left_w = (width - gutter) * 46 // 100
        right_w = width - gutter - left_w
        row_heights = _split_heights(body_rows, (0.33, 0.34, 0.33))

        pairs = [
            (_build_air_panel, _build_obsidian_panel),
            (_build_stats_panel, _build_pulse_panel),
            (_build_network_node_panel, _build_knowledge_panel),
        ]
        for (left_fn, right_fn), box_h in zip(pairs, row_heights):
            # Usable interior dimensions inside "│ " + content + " │" and top/bottom borders.
            l_title, l_tag, l_st, l_lines = left_fn(state, max(1, left_w - 4), max(1, box_h - 2))
            r_title, r_tag, r_st, r_lines = right_fn(state, max(1, right_w - 4), max(1, box_h - 2))
            l_box = _render_box(l_title, l_tag, l_st, l_lines, left_w, box_h)
            r_box = _render_box(r_title, r_tag, r_st, r_lines, right_w, box_h)
            for l_row, r_row in zip(l_box, r_box):
                combined = _truncate_spans(l_row + [(" " * gutter, "dim")] + r_row, width, pad=True)
                rendered.append(combined)
    else:
        compact: list[StyledLine] = []
        builders = (
            _build_air_panel,
            _build_network_node_panel,
            _build_stats_panel,
            _build_obsidian_panel,
            _build_pulse_panel,
            _build_knowledge_panel,
        )
        for builder in builders:
            title, tag, tag_st, lines = builder(state, width, 4)
            hdr: StyledLine = [(title, "title")]
            if tag:
                hdr.append((f" · {tag}", tag_st))
            compact.append(hdr)
            compact.extend(lines[:3])
            compact.append(_line(""))
        for line in compact[:body_rows]:
            rendered.append(_truncate_spans(line, width, pad=True))
        while len(rendered) < 2 + body_rows:
            rendered.append(_line(" " * width, "dim"))

    rendered.append(_truncate_spans(ftr_line, width))
    return rendered[:rows]


def render_grid_text(
    state: WatchboardState,
    rows: int,
    cols: int,
    command: str = "",
) -> list[str]:
    return ["".join(text for text, _ in line) for line in render_grid(state, rows, cols, command)]


def render_plain(state: WatchboardState) -> str:
    sections: list[str] = [
        f"sOSINT v{state.version}  /  BANGKOK WATCHBOARD",
        _clocks_text(state.now),
        "",
    ]
    for _, _, builder in PANEL_BUILDERS:
        title, tag, _, lines = builder(state, 96, 20)
        suffix = f" [{tag}]" if tag else ""
        sections.append(f"── {title}{suffix} ──")
        for styled in lines:
            text = "".join(part for part, _ in styled)
            sections.append(text)
        sections.append("")
    return "\n".join(sections).rstrip()
