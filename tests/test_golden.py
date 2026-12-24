#!/usr/bin/env python3
"""Golden frame, offline fixture switch, and driver CLI tests for sOSINT."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from layout import display_width
from tools.drive import DEFAULT_GOLDEN_DIR, check_golden, golden_filename, render_fixture_frame
from tools.fixtures import GOLDEN_SIZES, SCENARIOS
import watchboard

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
FORBIDDEN_IDENTIFIERS = (
    "192.168.",
    "10.0.",
    "AIS Fibre",
    "True Internet",
    "AS133481",
    "AS131090",
    "2405:9800:",
)


class TestGoldenFramesAndDriver(unittest.TestCase):
    def test_all_golden_frames_match_and_fit(self):
        expected_files = {
            golden_filename(scenario, rows, cols)
            for scenario in SCENARIOS
            for rows, cols in GOLDEN_SIZES
        }
        actual_files = {
            name for name in os.listdir(DEFAULT_GOLDEN_DIR) if name.endswith(".txt")
        }
        self.assertEqual(len(expected_files), 24)
        self.assertEqual(actual_files, expected_files)
        self.assertEqual(check_golden(DEFAULT_GOLDEN_DIR), [])

        for scenario in SCENARIOS:
            for rows, cols in GOLDEN_SIZES:
                path = os.path.join(DEFAULT_GOLDEN_DIR, golden_filename(scenario, rows, cols))
                with open(path, encoding="utf-8") as handle:
                    lines = handle.read().splitlines()
                self.assertLessEqual(len(lines), rows, f"{path}: {len(lines)} > {rows}")
                for line in lines:
                    self.assertLessEqual(
                        display_width(line),
                        cols - 1,
                        f"{path}: {display_width(line)} > {cols - 1}: {line!r}",
                    )

    def test_scenario_invariants(self):
        full_lines, full_metrics = render_fixture_frame("full", 60, 210)
        full_text = "\n".join(full_lines)
        self.assertGreaterEqual(full_metrics["non_blank_body_rows"], 40)
        self.assertIn("299▲  712c", full_text)
        self.assertIn("local service only", full_text)
        self.assertIn("spark", full_metrics["styles_used"])

        sync_lines, _ = render_fixture_frame("startup-syncing", 60, 210)
        sync_text = "\n".join(sync_lines)
        self.assertIn("SYNCING", sync_text)
        self.assertIn("Checking…", sync_text)

        fail_lines, _ = render_fixture_frame("all-failed", 60, 210)
        fail_text = "\n".join(fail_lines)
        self.assertIn("Unavailable", fail_text)
        self.assertIn("Local gateway status unavailable", fail_text)
        self.assertNotIn("HERMES  Checking…", fail_text)

        stale_lines, _ = render_fixture_frame("stale-after-valid", 60, 210)
        stale_text = "\n".join(stale_lines)
        self.assertIn("24.5 µg/m³", stale_text)
        self.assertIn("Example Vault", stale_text)
        air_hdr = next(line for line in stale_lines if "BANGKOK AIR & ENV" in line)
        obs_hdr = next(line for line in stale_lines if "OBSIDIAN VAULT" in line)
        self.assertIn("STALE", air_hdr)
        self.assertIn("STALE", obs_hdr)

        fallback_lines, _ = render_fixture_frame("model-fallback", 60, 210)
        self.assertIn("model estimate, not a station", "\n".join(fallback_lines))

        novault_lines, _ = render_fixture_frame("no-vault", 60, 210)
        novault_text = "\n".join(novault_lines)
        self.assertIn("Disabled via --no-vault", novault_text)
        self.assertIn("OFF", novault_text)

    def test_golden_frames_contain_only_synthetic_identifiers(self):
        for name in sorted(os.listdir(DEFAULT_GOLDEN_DIR)):
            if not name.endswith(".txt"):
                continue
            path = os.path.join(DEFAULT_GOLDEN_DIR, name)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for token in FORBIDDEN_IDENTIFIERS:
                self.assertNotIn(token, text, f"unexpected live-looking identifier {token!r} in {name}")
            if name.startswith(("full@", "stale-after-valid@", "model-fallback@")):
                self.assertIn("Example Vault", text, f"missing synthetic vault label in {name}")

    def test_fixture_env_switch_runs_offline_without_network_or_subprocess(self):
        args = argparse.Namespace(station="50t", interval=15, vault=None, no_vault=False, brightness="low")

        def _forbid(*_a, **_kw):
            raise AssertionError("must stay offline when SOSINT_FIXTURE is set")

        with (
            patch.dict(os.environ, {"SOSINT_FIXTURE": "full"}, clear=False),
            patch("feeds.fetch_json", side_effect=_forbid),
            patch("feeds.subprocess.run", side_effect=_forbid),
        ):
            output = watchboard.run_once(args)

        self.assertIn("Example Vault", output)
        self.assertIn("2001:db8:1234:5678::1", output)

    def test_drive_frame_cli_cold_start(self):
        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(REPO_ROOT, "tools", "drive.py"),
                "frame",
                "--scenario",
                "full",
                "--size",
                "60x210",
                "--metrics-only",
                "--check",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        metrics = json.loads(proc.stdout)
        self.assertEqual(metrics["overflow_lines"], 0)
        self.assertLessEqual(metrics["rows_rendered"], 60)
        self.assertGreaterEqual(metrics["non_blank_body_rows"], 40)


if __name__ == "__main__":
    unittest.main()
