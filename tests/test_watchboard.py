#!/usr/bin/env python3
"""Offline fixture unit tests for sOSINT feeds, layout, and watchboard."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import feeds
from layout import (
    PanelState,
    WatchboardState,
    display_width,
    render_grid,
    render_grid_text,
    render_plain,
    sparkline,
)
import watchboard


class TestAirQualityAndHermes(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, 16, 0, tzinfo=feeds.BKK)

    def test_station_reading_success_and_nearby(self):
        payload = {
            "stations": [
                {
                    "stationID": "50t",
                    "areaEN": "Chulalongkorn Hospital",
                    "AQILast": {
                        "PM25": {"value": "28.5"},
                        "date": "2026-12-21",
                        "time": "15:00",
                    },
                },
                {
                    "stationID": "02t",
                    "areaEN": "Phaya Thai, Bangkok",
                    "AQILast": {
                        "PM25": {"value": "31.0"},
                        "date": "2026-12-21",
                        "time": "15:00",
                    },
                },
                {
                    "stationID": "59t",
                    "areaEN": "Din Daeng, Bangkok",
                    "AQILast": {
                        "PM25": {"value": "35.5"},
                        "date": "2026-12-21",
                        "time": "15:00",
                    },
                },
            ]
        }
        reading = feeds.station_reading(payload, "50t")
        self.assertAlmostEqual(reading.value, 28.5)
        self.assertIn("Air4Thai 50t", reading.source)
        self.assertFalse(feeds.is_old(reading, self.now))

        nearby = feeds.parse_bkk_stations(payload, "50t", limit=4)
        self.assertEqual(len(nearby), 2)
        self.assertEqual(nearby[0][0], "02t")
        self.assertAlmostEqual(nearby[0][2], 31.0)
        self.assertEqual(nearby[1][0], "59t")

    def test_model_fallback_label(self):
        payload = {"current": {"pm2_5": 17.2, "time": "2026-12-21T15:00"}}
        reading = feeds.model_reading(payload)
        self.assertAlmostEqual(reading.value, 17.2)
        self.assertIn("model estimate, not a station", reading.source)

    def test_old_reading_marked_stale(self):
        old_reading = feeds.Reading(22.0, "Air4Thai 50t · Test", self.now - timedelta(hours=4))
        self.assertTrue(feeds.is_old(old_reading, self.now))
        state = WatchboardState(version="0.1.0", station_id="50t", now=self.now)
        state.air = PanelState(data=old_reading, updated_at=self.now, failed=False, checking=False)
        text = render_plain(state)
        self.assertIn("STALE", text)

    def test_both_feeds_fail_after_valid_read_keeps_value_as_stale(self):
        valid = feeds.Reading(31.0, "Air4Thai 50t · Test", self.now - timedelta(minutes=20))
        state = WatchboardState(version="0.1.0", station_id="50t", now=self.now)
        watchboard._apply_result(state, "air", valid, self.now)
        watchboard._apply_result(state, "air", None, self.now)
        self.assertIs(state.air.data, valid)
        self.assertTrue(state.air.failed)
        text = render_plain(state)
        self.assertIn("31 µg/m³", text)
        self.assertIn("STALE", text)

    def test_air_tuple_result_updates_stations(self):
        valid = feeds.Reading(29.0, "Air4Thai 50t · Test", self.now - timedelta(minutes=10))
        stations = (("02t", "Phaya Thai", 31.0),)
        state = WatchboardState(version="0.1.0", station_id="50t", now=self.now)
        watchboard._apply_result(state, "air", (valid, stations), self.now)
        self.assertIs(state.air.data, valid)
        self.assertEqual(state.air_stations, stations)

    def test_no_reading_at_startup_reports_unavailable(self):
        state = WatchboardState(version="0.1.0", station_id="50t", now=self.now)
        watchboard._apply_result(state, "air", None, self.now)
        self.assertIn("Unavailable", render_plain(state))

    def test_hermes_status_parsing_and_local_label(self):
        class FakeProc:
            def __init__(self, rc, out):
                self.returncode = rc
                self.stdout = out

        with patch("feeds.subprocess.run", return_value=FakeProc(0, "  state = running\n")):
            self.assertIs(feeds.gateway_status(), feeds.HermesStatus.RUNNING)
        with patch("feeds.subprocess.run", return_value=FakeProc(0, "  state = not running\n")):
            self.assertIs(feeds.gateway_status(), feeds.HermesStatus.NOT_RUNNING)
        with patch("feeds.subprocess.run", return_value=FakeProc(1, "")):
            self.assertIs(feeds.gateway_status(), feeds.HermesStatus.UNAVAILABLE)

        state = WatchboardState(version="0.1.0", station_id="50t", now=self.now)
        state.hermes = PanelState(
            data=feeds.HermesStatus.RUNNING,
            updated_at=self.now,
            failed=False,
            checking=False,
        )
        self.assertIn("local service only", render_plain(state))

    def test_obsidian_failure_preserves_last_valid_data_and_marks_stale(self):
        summary = feeds.ObsidianSummary(
            vault_name="demo",
            vault_path="/tmp/demo",
            total_notes=5,
            activity_7d=(0, 1, 0, 2, 0, 1, 1),
            recent_notes=(("Note A", "1h ago"),),
            tasks=(),
            resurfaced_title="Note A",
            resurfaced_age="1h ago",
            resurfaced_excerpt="Excerpt text for testing stale obsidian handling.",
            status="ok",
        )
        state = WatchboardState(version="0.2.0", station_id="50t", now=self.now)
        watchboard._apply_result(state, "obsidian", summary, self.now)
        watchboard._apply_result(state, "obsidian", None, self.now)
        self.assertIs(state.obsidian.data, summary)
        self.assertTrue(state.obsidian.failed)
        self.assertIn("STALE", render_plain(state))

    def test_hermes_none_at_startup_renders_unavailable_not_checking(self):
        state = WatchboardState(version="0.2.0", station_id="50t", now=self.now)
        watchboard._apply_result(state, "hermes", None, self.now)
        self.assertTrue(state.hermes.failed)
        plain = render_plain(state)
        self.assertIn("Local gateway status unavailable", plain)
        self.assertNotIn("HERMES  Checking…", plain)

    def test_hermes_failure_preserves_last_valid_status(self):
        state = WatchboardState(version="0.2.0", station_id="50t", now=self.now)
        watchboard._apply_result(state, "hermes", feeds.HermesStatus.RUNNING, self.now)
        watchboard._apply_result(state, "hermes", None, self.now)
        self.assertIs(state.hermes.data, feeds.HermesStatus.RUNNING)
        self.assertTrue(state.hermes.failed)

    def test_hung_job_expires_and_does_not_block_due_refresh(self):
        state = WatchboardState(version="0.2.0", station_id="50t", now=self.now)
        valid_egress = feeds.EgressInfo("203.0.113.10", "AS64512", "Example ISP", "Example City", "ZZ", "api.ip.sb")
        state.egress = PanelState(data=valid_egress, updated_at=self.now, failed=False, checking=True)
        state.syncing = True
        pending = {"egress": 0.0}

        # Not expired at t=20
        expired = watchboard._expire_timed_out_jobs(state, pending, now_mono=20.0, timeout_secs=30.0)
        self.assertEqual(expired, [])
        self.assertIn("egress", pending)
        self.assertTrue(state.egress.checking)
        self.assertTrue(state.syncing)

        # _next_wait_secs wakes for upcoming job timeout even while pending is non-empty
        wait_timeout = watchboard._next_wait_secs(
            now_dt=self.now.replace(second=0, microsecond=0),
            now_mono=20.0,
            due=900.0,
            pending=pending,
            timeout_secs=30.0,
        )
        self.assertAlmostEqual(wait_timeout, 10.0, delta=0.1)

        # _next_wait_secs wakes for upcoming due time even while pending is non-empty
        wait_due = watchboard._next_wait_secs(
            now_dt=self.now.replace(second=0, microsecond=0),
            now_mono=20.0,
            due=25.0,
            pending=pending,
            timeout_secs=30.0,
        )
        self.assertAlmostEqual(wait_due, 5.0, delta=0.1)

        # Never returns < 0.05 (no busy-spin)
        wait_floor = watchboard._next_wait_secs(
            now_dt=self.now.replace(second=59, microsecond=990000),
            now_mono=50.0,
            due=10.0,
            pending=pending,
            timeout_secs=30.0,
        )
        self.assertGreaterEqual(wait_floor, 0.05)

        # Expired at t=35: removes from pending, marks failed, preserves data, clears syncing
        expired = watchboard._expire_timed_out_jobs(state, pending, now_mono=35.0, timeout_secs=30.0)
        self.assertEqual(expired, ["egress"])
        self.assertEqual(pending, {})
        self.assertFalse(state.egress.checking)
        self.assertTrue(state.egress.failed)
        self.assertIs(state.egress.data, valid_egress)
        self.assertFalse(state.syncing)

    def test_readonly_subprocess_allowlist_rejects_disallowed_command(self):
        with self.assertRaises(ValueError):
            feeds._run_readonly(["/bin/launchctl", "kickstart", "gui/501/ai.hermes.gateway"])


class TestObsidianScanner(unittest.TestCase):
    def test_scan_obsidian_vault_strips_inline_metadata_and_counts_folders(self):
        now = datetime(2026, 12, 21, 16, 0, tzinfo=feeds.BKK)
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".obsidian"))
            os.makedirs(os.path.join(tmp, "Daily"))
            os.makedirs(os.path.join(tmp, "Notes"))
            with open(os.path.join(tmp, ".obsidian", "hidden.md"), "w", encoding="utf-8") as f:
                f.write("- [ ] should ignore\n")

            daily = os.path.join(tmp, "Daily", "2026-12-21.md")
            with open(daily, "w", encoding="utf-8") as f:
                f.write(
                    "---\ntags: [daily]\n---\n"
                    "Created date: 2026-12-21\n"
                    "Created month: 2026-12\n"
                    "Tags: General\n"
                    "Rating:: 9\n"
                    "#daily #bangkok\n"
                    "# Today\n"
                    "- [ ] Review homelab backup\n"
                    "- [x] Completed item\n"
                    "- [ ] อ่านบันทึกกรุงเทพฯ\n"
                    "Actual body content about quiet terminal monitoring.\n"
                )

            note2 = os.path.join(tmp, "Notes", "CAP Theorem.md")
            with open(note2, "w", encoding="utf-8") as f:
                f.write(
                    "Created date: 2026-12-10\n"
                    "Partition tolerance is mandatory in distributed WAN systems.\n"
                )
            # Freeze both fixture mtimes to the test clock.
            daily_ts = now.timestamp()
            os.utime(daily, (daily_ts, daily_ts))
            old_ts = (now - timedelta(days=3)).timestamp()
            os.utime(note2, (old_ts, old_ts))

            summary = feeds.scan_obsidian_vault(tmp, cycle=0, now=now)
            self.assertEqual(summary.status, "ok")
            self.assertEqual(summary.total_notes, 2)
            self.assertEqual(summary.modified_7d, 2)
            self.assertEqual(summary.modified_30d, 2)
            self.assertEqual(dict(summary.top_folders), {"Daily": 1, "Notes": 1})
            self.assertIn("Review homelab backup", summary.tasks)
            self.assertIn("อ่านบันทึกกรุงเทพฯ", summary.tasks)
            self.assertTrue(all("should ignore" not in t for t in summary.tasks))
            self.assertTrue(all("Completed item" not in t for t in summary.tasks))
            self.assertNotIn("Created date:", summary.resurfaced_excerpt)
            self.assertNotIn("Tags:", summary.resurfaced_excerpt)
            self.assertNotIn("Rating::", summary.resurfaced_excerpt)
            self.assertNotIn("#daily", summary.resurfaced_excerpt)


class TestExpandedParsersAndLayout(unittest.TestCase):
    def test_parse_weather_and_trend_expanded(self):
        wx_data = {
            "current": {
                "temperature_2m": 29.7,
                "apparent_temperature": 31.1,
                "relative_humidity_2m": 50,
                "wind_speed_10m": 10.2,
                "pressure_msl": 1011.9,
                "cloud_cover": 37,
                "uv_index": 1.75,
            },
            "daily": {
                "time": ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"],
                "temperature_2m_max": [32.0, 33.0, 31.5, 32.5],
                "temperature_2m_min": [23.0, 24.0, 23.5, 22.0],
                "precipitation_probability_max": [10, 20, 45, 5],
                "sunrise": ["2026-12-21T06:36", "2026-12-22T06:36", "2026-12-23T06:37", "2026-12-24T06:37"],
                "sunset": ["2026-12-21T17:55", "2026-12-22T17:56", "2026-12-23T17:56", "2026-12-24T17:57"],
                "uv_index_max": [7.5, 8.1, 6.9, 8.0],
            },
        }
        aq_data = {
            "current": {"pm2_5": 18.7, "pm10": 19.3, "us_aqi": 85, "ozone": 179.0, "nitrogen_dioxide": 11.2},
            "hourly": {"pm2_5": [float(i + 5) for i in range(48)]},
        }
        parsed = feeds.parse_weather_and_trend(wx_data, aq_data)
        self.assertAlmostEqual(parsed.feels_like_c, 31.1)
        self.assertAlmostEqual(parsed.pressure_hpa, 1011.9)
        self.assertEqual(parsed.sunrise, "06:36")
        self.assertEqual(parsed.sunset, "17:55")
        self.assertEqual(parsed.cams_aqi, 85)
        self.assertEqual(len(parsed.trend_past_pm25), 24)
        self.assertEqual(len(parsed.trend_fcst_pm25), 24)
        self.assertEqual(len(parsed.forecast_days), 3)
        self.assertEqual(parsed.forecast_days[1][3], 45)

    def test_parse_fx_10_pairs(self):
        day1 = {"THB": 34.0, "EUR": 0.92, "GBP": 0.78, "SGD": 1.34, "AUD": 1.52, "CHF": 0.88, "JPY": 150.0, "KRW": 1400.0, "CNY": 7.2, "MYR": 4.4}
        day2 = {"THB": 34.5, "EUR": 0.92, "GBP": 0.78, "SGD": 1.35, "AUD": 1.51, "CHF": 0.87, "JPY": 152.0, "KRW": 1420.0, "CNY": 7.25, "MYR": 4.42}
        fx = feeds.parse_fx({"rates": {"2026-12-10": day1, "2026-12-18": day2}})
        self.assertEqual(fx.date, "2026-12-18")
        self.assertEqual(len(fx.pairs), 10)
        usd_label, usd_val, usd_pct, _ = fx.pairs[0]
        self.assertEqual(usd_label, "USD")
        self.assertAlmostEqual(usd_val, 34.5)
        self.assertAlmostEqual(usd_pct, (34.5 - 34.0) / 34.0 * 100.0)
        self.assertEqual(fx.pairs[6][0], "100 JPY")
        self.assertEqual(fx.pairs[7][0], "1000 KRW")

    def test_parse_worldbank(self):
        data = [
            {"page": 1},
            [
                {"date": "2025", "value": 92.25},
                {"date": "2024", "value": 89.5},
                {"date": "2023", "value": None},
            ],
        ]
        macro = feeds.parse_worldbank(data, "IT.NET.USER.ZS", "Internet Users", "%")
        self.assertEqual(macro.latest_year, "2025")
        self.assertAlmostEqual(macro.latest_value, 92.25)
        self.assertEqual(macro.series, (89.5, 92.25))

    def test_parse_wikipedia_featured_and_hn(self):
        data = {
            "mostread": {
                "articles": [
                    {"title": "Main_Page", "normalizedtitle": "Main Page", "views": 9999999},
                    {"title": "Special:Search", "normalizedtitle": "Special:Search", "views": 500000},
                    {"title": "BGP_hijacking", "normalizedtitle": "BGP hijacking", "views": 412300},
                ]
            },
            "tfa": {"normalizedtitle": "Martinique macaw", "extract": "A hypothetical extinct species."},
            "onthisday": [{"year": 2013, "text": "Gaia launched."}],
        }
        wiki = feeds.parse_wikipedia_featured(data, date_label="20 Dec")
        self.assertEqual(wiki.mostread, (("BGP hijacking", 412300),))
        self.assertEqual(
            feeds.parse_hn_item({"type": "story", "title": "SQLite WAL", "score": 321, "descendants": 712}),
            ("SQLite WAL", 321, 712),
        )
        self.assertIsNone(feeds.parse_hn_item({"type": "story", "title": "Gone", "deleted": True}))

    def test_parse_egress_and_lsof(self):
        ipsb = feeds.parse_egress_ipsb(
            {"ip": "203.0.113.1", "asn": 64512, "asn_organization": "Example ISP", "city": "Example City", "country_code": "ZZ"}
        )
        self.assertEqual(ipsb.asn, "AS64512")
        ipinfo = feeds.parse_egress_ipinfo(
            {"ip": "203.0.113.2", "org": "AS64513 Example Transit", "city": "Example City", "country": "ZZ"}
        )
        self.assertEqual(ipinfo.asn, "AS64513")

        lsof_sample = (
            "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
            "AirPlay 830 u 6u IPv4 0x1 0t0 TCP *:7000 (LISTEN)\n"
            "python3 900 u 5u IPv4 0x2 0t0 TCP 127.0.0.1:8080 (LISTEN)\n"
            "rapport 644 u 9u IPv6 0x3 0t0 TCP [fe80::1]:50556->[fe80::2]:52704 (ESTABLISHED)\n"
        )
        self.assertEqual(feeds._parse_lsof_tcp(lsof_sample), (2, 1, (":7000", ":8080")))

    def test_hn_comments_never_truncated_and_fullscreen_density(self):
        now = datetime(2026, 12, 21, 16, 0, tzinfo=feeds.BKK)
        state = WatchboardState(version="0.1.0", station_id="50t", now=now)
        state.air = PanelState(
            data=feeds.Reading(24.0, "Air4Thai 50t · กรุงเทพมหานคร", now),
            updated_at=now,
            checking=False,
        )
        state.air_stations = (("02t", "Phaya Thai", 26.5), ("59t", "Din Daeng", 30.2))
        state.weather = PanelState(
            data=feeds.WeatherTrend(
                29.7, 50.0, 10.2,
                feels_like_c=31.1, pressure_hpa=1012.0, cloud_pct=37.0, uv_index=1.8,
                sunrise="06:36", sunset="17:55",
                forecast_days=(("Tue 22 Dec", 24.0, 33.0, 10, 8.0), ("Wed 23 Dec", 23.0, 31.0, 35, 7.0)),
                trend_past_pm25=tuple(float(i + 5) for i in range(24)),
                trend_fcst_pm25=tuple(float(i + 8) for i in range(24)),
                cams_aqi=85, cams_pm10=19.3, cams_o3=179.0, cams_no2=11.2,
            ),
            updated_at=now,
            checking=False,
        )
        state.obsidian = PanelState(
            data=feeds.ObsidianSummary(
                vault_name="Example Vault",
                vault_path="/tmp/vault",
                total_notes=1234,
                activity_7d=(1, 0, 3, 2, 5, 1, 4),
                recent_notes=tuple((f"Note {i}", f"{i}h ago") for i in range(1, 9)),
                tasks=("Example task A", "Example task B"),
                resurfaced_title="Example Note",
                resurfaced_age="5d ago",
                resurfaced_excerpt="Quiet terminal watchboard with unicode ทดสอบ text for IPS display.",
                status="ok",
                modified_7d=16,
                modified_30d=48,
                top_folders=(("Daily", 500), ("Notes", 400)),
            ),
            updated_at=now,
            checking=False,
        )
        state.fx = PanelState(
            data=feeds.FxData(
                date="2026-12-18",
                pairs=tuple((lbl, 34.0 + i, 0.5 - i * 0.1, (34.0, 34.2, 34.4)) for i, lbl in enumerate(
                    ("USD", "EUR", "GBP", "SGD", "AUD", "CHF", "100 JPY", "1000 KRW", "CNY", "MYR")
                )),
            ),
            updated_at=now,
            checking=False,
        )
        state.macro = PanelState(
            data=tuple(
                feeds.MacroData(code, label, unit, "2025", 50.0 + i, (40.0, 45.0, 50.0 + i))
                for i, (code, label, unit) in enumerate(feeds.WORLDBANK_INDICATORS)
            ),
            updated_at=now,
            checking=False,
        )
        state.wiki = PanelState(
            data=feeds.WikiFeatured(
                date_label="20 Dec",
                mostread=tuple((f"Topic {i}", 100000 + i * 1000) for i in range(10)),
                tfa_title="Martinique macaw",
                tfa_extract="A hypothetical extinct species of macaw described in 1905.",
                onthisday=((2016, "Event one."), (2013, "Gaia launched."), (1968, "Apollo 8 launched.")),
            ),
            updated_at=now,
            checking=False,
        )
        state.hn = PanelState(
            data=tuple(
                (f"Ask HN: Very long technical title number {i} about distributed systems and observability", 299, 712)
                for i in range(10)
            ),
            updated_at=now,
            checking=False,
        )
        state.egress = PanelState(
            data=feeds.EgressInfo("2001:db8:1234:5678:9abc:def0:1234:5678", "AS64512", "Example ISP", "Example City", "ZZ", "api.ip.sb"),
            updated_at=now,
            checking=False,
        )
        state.net_local = PanelState(
            data=feeds.NetworkLocal(
                "en0", "192.0.2.1", "192.0.2.53", False, 10, 12,
                local_ip="192.0.2.103", dns_servers=("192.0.2.53", "198.51.100.53"),
                lat_9999_ms=15, tcp_listen=23, tcp_estab=79, listen_ports=(":5000", ":8080"),
            ),
            updated_at=now,
            checking=False,
        )
        state.hermes = PanelState(data=feeds.HermesStatus.RUNNING, updated_at=now, checking=False)
        state.host = PanelState(
            data=feeds.HostLocal((0.4, 0.5, 0.6), "2d, 03:15", 50, 128.0, "8.0/16G (50%)", 8, "macOS example · arm64 · 8c", "AC Power · 80% charged"),
            updated_at=now,
            checking=False,
        )

        # Verify spark style is actually emitted and all presets exist.
        styled = render_grid(state, 60, 210)
        style_keys = {style for line in styled for _, style in line}
        self.assertIn("spark", style_keys)
        self.assertEqual(set(watchboard.BRIGHTNESS_PALETTES.keys()), {"low", "ultra", "normal"})
        for preset in watchboard.BRIGHTNESS_PALETTES.values():
            self.assertEqual(preset["bg"], 16)

        for rows, cols in ((60, 210), (55, 200), (35, 120), (24, 75)):
            lines = render_grid_text(state, rows, cols, command="/ref")
            self.assertLessEqual(len(lines), rows)
            for line in lines:
                self.assertLessEqual(
                    display_width(line),
                    cols - 1,
                    f"overflow at {rows}x{cols}: {display_width(line)} > {cols - 1}: {line!r}",
                )
            if cols >= 120:
                joined = "\n".join(lines)
                self.assertIn("299▲  712c", joined)

        # Ensure fullscreen density fills most rows (no giant empty panel voids).
        full_lines = render_grid_text(state, 60, 210)
        non_blank_body = sum(
            1 for line in full_lines[2:-1]
            if line.strip("│┌┐└┘─ ")
        )
        self.assertGreaterEqual(non_blank_body, 40)

    def test_sparkline(self):
        s = sparkline([1, 2, 3, 4, 5])
        self.assertEqual(len(s), 5)
        self.assertEqual(s[0], "▁")
        self.assertEqual(s[-1], "█")

    def test_feed_registry_matches_state_and_fixtures(self):
        from tools import fixtures

        registry_keys = [spec.key for spec in watchboard.FEED_REGISTRY]
        self.assertEqual(len(registry_keys), len(set(registry_keys)))
        fresh = WatchboardState(version="0.0.0-test", station_id="50t", now=datetime(2026, 12, 21, 16, 0, tzinfo=feeds.BKK))
        state_panel_keys = {
            f.name for f in dataclasses.fields(WatchboardState) if isinstance(getattr(fresh, f.name), PanelState)
        }
        self.assertEqual(set(registry_keys), state_panel_keys)
        self.assertEqual(set(registry_keys), set(fixtures.fixture_jobs("full").keys()))

        repo_root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        proc = subprocess.run(
            [sys.executable, os.path.join(repo_root, "tools", "drive.py"), "map"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for key in registry_keys:
            self.assertIn(key, proc.stdout)
        self.assertIn("BANGKOK AIR & ENV", proc.stdout)
        self.assertIn("KNOWLEDGE & REFERENCE", proc.stdout)


class TestMacosFullscreen(unittest.TestCase):
    def test_should_auto_fullscreen_conditions(self):
        with (
            patch.object(watchboard.sys, "platform", "darwin"),
            patch.dict(os.environ, {}, clear=True),
        ):
            self.assertTrue(watchboard._should_auto_fullscreen())

        with (
            patch.object(watchboard.sys, "platform", "linux"),
            patch.dict(os.environ, {}, clear=True),
        ):
            self.assertFalse(watchboard._should_auto_fullscreen())

        for env in (
            {"SSH_CONNECTION": "1.2.3.4 12345 5.6.7.8 22"},
            {"SSH_TTY": "/dev/ttys001"},
            {"SOSINT_FIXTURE": "full"},
        ):
            with (
                patch.object(watchboard.sys, "platform", "darwin"),
                patch.dict(os.environ, env, clear=True),
            ):
                self.assertFalse(watchboard._should_auto_fullscreen(), env)

    def test_enter_and_exit_macos_fullscreen_parsing_and_argv(self):
        entered = subprocess.CompletedProcess([], 0, stdout="entered:Warp\n", stderr="")
        with patch("watchboard._run_macos_fullscreen_script", return_value=entered):
            self.assertEqual(watchboard._enter_macos_fullscreen(), "Warp")

        unchanged = subprocess.CompletedProcess([], 0, stdout="unchanged\n", stderr="")
        with patch("watchboard._run_macos_fullscreen_script", return_value=unchanged):
            self.assertIsNone(watchboard._enter_macos_fullscreen())

        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="not allowed")
        with patch("watchboard._run_macos_fullscreen_script", return_value=failed):
            self.assertIsNone(watchboard._enter_macos_fullscreen())

        with patch("watchboard._run_macos_fullscreen_script", return_value=None):
            self.assertIsNone(watchboard._enter_macos_fullscreen())

        exited = subprocess.CompletedProcess([], 0, stdout="exited\n", stderr="")
        with patch("watchboard._run_macos_fullscreen_script", return_value=exited) as mock_run:
            self.assertTrue(watchboard._exit_macos_fullscreen("Warp"))
            mock_run.assert_called_once_with(watchboard._MACOS_EXIT_FULLSCREEN_SCRIPT, "Warp")

    def test_macos_fullscreen_guard_lifecycle(self):
        with (
            patch("watchboard._should_auto_fullscreen", return_value=True),
            patch("watchboard._enter_macos_fullscreen", return_value="Warp") as mock_enter,
            patch("watchboard._exit_macos_fullscreen") as mock_exit,
        ):
            with watchboard._macos_fullscreen_guard(enabled=True) as app:
                self.assertEqual(app, "Warp")
            mock_enter.assert_called_once()
            mock_exit.assert_called_once_with("Warp")

        with (
            patch("watchboard._should_auto_fullscreen", return_value=True),
            patch("watchboard._enter_macos_fullscreen", return_value="Terminal") as mock_enter,
            patch("watchboard._exit_macos_fullscreen") as mock_exit,
        ):
            with self.assertRaises(KeyboardInterrupt):
                with watchboard._macos_fullscreen_guard(enabled=True):
                    raise KeyboardInterrupt
            mock_enter.assert_called_once()
            mock_exit.assert_called_once_with("Terminal")

        with (
            patch("watchboard._should_auto_fullscreen", return_value=True),
            patch("watchboard._enter_macos_fullscreen", return_value=None) as mock_enter,
            patch("watchboard._exit_macos_fullscreen") as mock_exit,
        ):
            with watchboard._macos_fullscreen_guard(enabled=True) as app:
                self.assertIsNone(app)
            mock_enter.assert_called_once()
            mock_exit.assert_not_called()

        with (
            patch("watchboard._should_auto_fullscreen", return_value=True),
            patch("watchboard._enter_macos_fullscreen") as mock_enter,
            patch("watchboard._exit_macos_fullscreen") as mock_exit,
        ):
            with watchboard._macos_fullscreen_guard(enabled=False) as app:
                self.assertIsNone(app)
            mock_enter.assert_not_called()
            mock_exit.assert_not_called()

    def test_next_brightness_cycles_and_falls_back(self):
        self.assertEqual(watchboard._next_brightness("low"), "ultra")
        self.assertEqual(watchboard._next_brightness("ultra"), "normal")
        self.assertEqual(watchboard._next_brightness("normal"), "low")
        self.assertEqual(watchboard._next_brightness("unknown"), "low")


class TestHiddenMode(unittest.TestCase):
    def test_hidden_redacts_sensitive_fields_and_preserves_public_data(self):
        from tools import fixtures

        state = fixtures.build_state("full")
        sensitive = (
            "2001:db8:1234:5678::1",
            "AS64512",
            "Example ISP",
            "Example City",
            "192.0.2.103",
            "192.0.2.1",
            "192.0.2.53",
            "198.51.100.53",
            ":5000",
            ":8080",
            "Example OS · arm64 · 8c",
            "Example Vault",
            "Daily",
            "Example task A",
            "Example Note 1",
            "Note 1",
        )
        visible_text = "\n".join(render_grid_text(state, 60, 210))
        for token in sensitive:
            self.assertIn(token, visible_text, f"expected synthetic token {token!r} when unhidden")

        state.hidden = True
        hidden_lines = render_grid_text(state, 60, 210)
        hidden_grid = "\n".join(hidden_lines)
        hidden_plain = render_plain(state)

        for rendered_name, rendered in (("grid", hidden_grid), ("plain", hidden_plain)):
            for token in sensitive:
                self.assertNotIn(token, rendered, f"sensitive token {token!r} leaked in {rendered_name}")
            self.assertIn("[hidden]", rendered, rendered_name)
            self.assertIn("HIDDEN", rendered, rendered_name)
            for public_token in ("1.1.1.1", "8.8.8.8", "9.9.9.9", "PM2.5", "FX vs THB", "HACKER NEWS", "Local gateway running"):
                self.assertIn(public_token, rendered, f"missing public token {public_token!r} in {rendered_name}")

        for line in hidden_lines:
            self.assertLessEqual(display_width(line), 209, line)

    def test_hidden_keeps_stale_tag_and_redacts_missing_vault_name(self):
        from tools import fixtures

        state = fixtures.build_state("stale-after-valid")
        state.hidden = True
        obs_hdr = next(line for line in render_grid_text(state, 60, 210) if "OBSIDIAN VAULT" in line)
        self.assertIn("STALE", obs_hdr)

        missing = fixtures.build_state("full")
        missing.hidden = True
        missing.obsidian = PanelState(
            data=feeds.ObsidianSummary(
                "SecretVaultName", "/tmp/secret", 0, (0,) * 7, (), (), "", "", "", status="missing"
            ),
            updated_at=missing.now,
            failed=False,
            checking=False,
        )
        plain = render_plain(missing)
        self.assertNotIn("SecretVaultName", plain)
        self.assertIn("Vault directory not found: [hidden]", plain)


if __name__ == "__main__":
    unittest.main()
