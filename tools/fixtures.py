#!/usr/bin/env python3
"""Strictly synthetic offline fixture states and job providers for sOSINT."""
from __future__ import annotations

from datetime import datetime, timedelta

from feeds import (
    BKK,
    WORLDBANK_INDICATORS,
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
)
from layout import PanelState, WatchboardState

FIXTURE_VERSION = "0.0.0-fixture"
FIXTURE_NOW = datetime(2026, 12, 21, 16, 0, tzinfo=BKK)
SCENARIOS = (
    "full",
    "startup-syncing",
    "all-failed",
    "stale-after-valid",
    "model-fallback",
    "no-vault",
)
GOLDEN_SIZES = ((60, 210), (55, 200), (35, 120), (24, 75))

_FX_FIXTURE_SPECS: tuple[tuple[str, float, float, float], ...] = (
    ("USD", 34.20, 0.45, 0.08),
    ("EUR", 36.60, -0.30, 0.09),
    ("GBP", 43.75, 0.15, 0.11),
    ("SGD", 26.30, -0.10, 0.05),
    ("AUD", 22.10, 0.80, 0.07),
    ("CHF", 39.40, -0.55, 0.10),
    ("100 JPY", 21.20, -1.20, 0.06),
    ("1000 KRW", 25.40, 0.35, 0.08),
    ("CNY", 5.10, 0.20, 0.02),
    ("MYR", 8.15, -0.25, 0.03),
)

_MACRO_BASE_VALUES: tuple[tuple[float, float], ...] = (
    (92.3, 1.8),
    (19.0, -0.4),
    (2.4, 0.3),
    (62.8, 0.9),
    (154.0, 2.5),
    (0.8, 0.2),
)


def _fx_data() -> FxData:
    pairs = []
    for idx, (label, latest, pct, step) in enumerate(_FX_FIXTURE_SPECS):
        direction = 1.0 if pct >= 0 else -1.0
        series = tuple(
            round(latest - direction * step * (9 - i) + (0.04 if (i + idx) % 3 == 0 else -0.02), 2)
            for i in range(10)
        )
        pairs.append((label, latest, pct, series))
    return FxData(
        date="2026-12-18",
        pairs=tuple(pairs),
    )


def _macro_data() -> tuple[MacroData, ...]:
    items: list[MacroData] = []
    for idx, (code, label, unit) in enumerate(WORLDBANK_INDICATORS):
        latest, step = _MACRO_BASE_VALUES[idx]
        series = tuple(round(latest - step * (5 - i), 2) for i in range(6))
        items.append(
            MacroData(
                indicator_id=code,
                label=label,
                unit=unit,
                latest_year="2025",
                latest_value=latest,
                series=series,
            )
        )
    return tuple(items)


def _obsidian_data(cycle: int) -> ObsidianSummary:
    return ObsidianSummary(
        vault_name="Example Vault",
        vault_path="/tmp/example-vault",
        total_notes=1234,
        activity_7d=(1, 0, 3, 2, 5, 1, 4),
        recent_notes=tuple((f"Note {i}", f"{i}h ago") for i in range(1, 9)),
        tasks=("Example task A", "Example task B", "Review fixture goldens"),
        resurfaced_title=f"Example Note {cycle + 1}",
        resurfaced_age="5d ago",
        resurfaced_excerpt="Quiet terminal watchboard with unicode ทดสอบ text for IPS display.",
        status="ok",
        modified_7d=16,
        modified_30d=48,
        top_folders=(("Daily", 500), ("Notes", 400), ("Archive", 334)),
    )


def _wiki_data() -> WikiFeatured:
    return WikiFeatured(
        date_label="20 Dec",
        mostread=tuple((f"Example Topic {i}", 412300 - i * 24500) for i in range(10)),
        tfa_title="Example Featured Article",
        tfa_extract=(
            "A concise synthetic encyclopedia extract used to verify wrapping, "
            "alignment, and panel density across narrow and fullscreen terminals."
        ),
        onthisday=(
            (1968, "Example historical mission launched into lunar orbit."),
            (2013, "Example space observatory began mapping stellar positions."),
            (2016, "Example open network specification reached stable release."),
        ),
    )


def _hn_data() -> tuple[tuple[str, int, int], ...]:
    return (
        ("Ask HN: Very long technical title number 0 about distributed systems and observability", 299, 712),
        ("Example Engineering Note: Deterministic state machines for CLI dashboards", 412, 1221),
        ("Show HN: Offline golden-frame verification for curses terminal apps", 184, 57),
        ("Example Protocol Postmortem: Handling stale reads gracefully", 231, 94),
        ("Notes on low-power IPS terminal palettes on true black backgrounds", 148, 41),
        ("Example Research Digest: Passive DNS and certificate transparency", 196, 63),
        ("Compact Unicode width handling across CJK, Thai, and emoji", 275, 118),
        ("Why bounded timeouts prevent silent scheduler stalls", 329, 145),
        ("Example Database Study: Concurrent readers with WAL mode", 162, 38),
        ("Minimal stdlib-only monitoring tools for secondary displays", 214, 82),
    )


def _full_state(
    *,
    version: str,
    station_id: str,
    cycle: int,
    now: datetime,
) -> WatchboardState:
    state = WatchboardState(
        version=version,
        station_id=station_id,
        now=now,
        cycle=cycle,
        syncing=False,
        next_sync=now + timedelta(minutes=15),
    )
    state.air = PanelState(
        data=Reading(
            24.5,
            f"Air4Thai {station_id} · Example Station, Bangkok",
            now - timedelta(minutes=25),
        ),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.air_stations = (
        ("02t", "Example North", 26.5),
        ("59t", "Example East", 30.2),
        ("61t", "Example West", 22.8),
        ("52t", "Example South", 28.1),
    )
    state.weather = PanelState(
        data=WeatherTrend(
            29.7,
            50.0,
            10.2,
            feels_like_c=31.1,
            pressure_hpa=1012.0,
            cloud_pct=37.0,
            uv_index=1.8,
            sunrise="06:36",
            sunset="17:55",
            forecast_days=(
                ("Tue 22 Dec", 24.0, 33.0, 10, 8.0),
                ("Wed 23 Dec", 23.0, 31.0, 35, 7.0),
                ("Thu 24 Dec", 22.0, 32.0, 15, 7.5),
            ),
            trend_past_pm25=tuple(float(i + 5) for i in range(24)),
            trend_fcst_pm25=tuple(float(i + 8) for i in range(24)),
            cams_aqi=85,
            cams_pm10=19.3,
            cams_o3=179.0,
            cams_no2=11.2,
        ),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.obsidian = PanelState(
        data=_obsidian_data(cycle),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.fx = PanelState(
        data=_fx_data(),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.macro = PanelState(
        data=_macro_data(),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.wiki = PanelState(
        data=_wiki_data(),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.hn = PanelState(
        data=_hn_data(),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.egress = PanelState(
        data=EgressInfo(
            "2001:db8:1234:5678::1",
            "AS64512",
            "Example ISP",
            "Example City",
            "ZZ",
            "api.ip.sb",
        ),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.net_local = PanelState(
        data=NetworkLocal(
            "en0",
            "192.0.2.1",
            "192.0.2.53",
            False,
            10,
            12,
            local_ip="192.0.2.103",
            dns_servers=("192.0.2.53", "198.51.100.53"),
            lat_9999_ms=15,
            tcp_listen=12,
            tcp_estab=34,
            listen_ports=(":5000", ":8080"),
        ),
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.hermes = PanelState(
        data=HermesStatus.RUNNING,
        updated_at=now,
        failed=False,
        checking=False,
    )
    state.host = PanelState(
        data=HostLocal(
            (1.25, 1.10, 0.95),
            "3d, 14:20",
            62,
            240.0,
            "12.0/24G (50%)",
            8,
            "Example OS · arm64 · 8c",
            "AC Power · 100% charged",
        ),
        updated_at=now,
        failed=False,
        checking=False,
    )
    return state


def build_state(
    scenario: str,
    *,
    version: str = FIXTURE_VERSION,
    station_id: str = "50t",
    cycle: int = 0,
    now: datetime = FIXTURE_NOW,
) -> WatchboardState:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown fixture scenario {scenario!r} (expected one of {', '.join(SCENARIOS)})")

    if scenario == "startup-syncing":
        return WatchboardState(
            version=version,
            station_id=station_id,
            now=now,
            cycle=cycle,
            syncing=True,
        )

    if scenario == "all-failed":
        state = WatchboardState(
            version=version,
            station_id=station_id,
            now=now,
            cycle=cycle,
            syncing=False,
        )
        for key in (
            "air",
            "weather",
            "obsidian",
            "fx",
            "macro",
            "wiki",
            "hn",
            "egress",
            "net_local",
            "hermes",
            "host",
        ):
            setattr(state, key, PanelState(data=None, updated_at=now, failed=True, checking=False))
        return state

    state = _full_state(version=version, station_id=station_id, cycle=cycle, now=now)

    if scenario == "stale-after-valid":
        state.air.data = Reading(
            24.5,
            f"Air4Thai {station_id} · Example Station, Bangkok",
            now - timedelta(hours=4),
        )
        for key in ("air", "weather", "obsidian", "fx", "macro", "wiki", "hn", "egress", "hermes"):
            getattr(state, key).failed = True
        return state

    if scenario == "model-fallback":
        state.air.data = Reading(
            18.4,
            "Open-Meteo / CAMS · model estimate, not a station",
            now - timedelta(minutes=20),
        )
        state.air_stations = ()
        return state

    if scenario == "no-vault":
        state.obsidian = PanelState(
            data=ObsidianSummary("", "", 0, (0,) * 7, (), (), "", "", "", status="disabled"),
            updated_at=now,
            failed=False,
            checking=False,
        )
        return state

    return state


def fixture_jobs(
    scenario: str,
    *,
    station_id: str = "50t",
    cycle: int = 0,
    include_macro: bool = True,
    now: datetime = FIXTURE_NOW,
) -> dict[str, object]:
    state = build_state(scenario, station_id=station_id, cycle=cycle, now=now)

    def _val(key: str):
        panel = getattr(state, key)
        if panel.failed and panel.data is None:
            return None
        return panel.data

    def _air_val():
        panel = state.air
        if panel.failed or panel.data is None:
            return (None, ())
        return (panel.data, state.air_stations)

    jobs: dict[str, object] = {
        "hermes": lambda: HermesStatus.UNAVAILABLE if state.hermes.failed else state.hermes.data,
        "host": lambda: _val("host"),
        "net_local": lambda: _val("net_local"),
        "obsidian": lambda: None if state.obsidian.failed else state.obsidian.data,
        "air": _air_val,
        "weather": lambda: None if state.weather.failed else state.weather.data,
        "fx": lambda: None if state.fx.failed else state.fx.data,
        "wiki": lambda: None if state.wiki.failed else state.wiki.data,
        "hn": lambda: None if state.hn.failed else state.hn.data,
        "egress": lambda: None if state.egress.failed else state.egress.data,
    }
    if include_macro:
        jobs["macro"] = lambda: None if state.macro.failed else state.macro.data
    return jobs
