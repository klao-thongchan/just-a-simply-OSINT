#!/usr/bin/env python3
"""PTY lifecycle, resize, command responsiveness, and idle CPU tests for sOSINT."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

from tools.drive import check_pty_result, run_pty_session

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


class TestPtyLifecycle(unittest.TestCase):
    def test_pty_exit_command_at_fullscreen(self):
        result = run_pty_session(scenario="full", size=(60, 210), keys="/exit\r")
        self.assertEqual(check_pty_result(result), [], result)

    def test_pty_quit_command_at_fullscreen(self):
        result = run_pty_session(scenario="full", size=(60, 210), keys="/quit\r")
        self.assertEqual(check_pty_result(result), [], result)

    def test_pty_resize_and_interactive_commands(self):
        result = run_pty_session(
            scenario="full",
            size=(60, 210),
            resize_to=(35, 120),
            keys="/refresh\r/next\r/quit\r",
        )
        self.assertEqual(check_pty_result(result), [], result)
        self.assertGreater(result["resized_output_bytes"], 0)

    def test_pty_tab_toggles_brightness_cleanly(self):
        result = run_pty_session(scenario="full", size=(60, 210), keys="\t\t\t/quit\r")
        self.assertEqual(check_pty_result(result), [], result)

    def test_pty_hidden_command_toggles_cleanly(self):
        result = run_pty_session(scenario="full", size=(60, 210), keys="/hidden\rhidden\r/quit\r")
        self.assertEqual(check_pty_result(result), [], result)

    def test_pty_idle_cpu_stays_minimal(self):
        result = run_pty_session(
            scenario="full",
            size=(60, 210),
            idle_secs=2.0,
            keys="/exit\r",
        )
        self.assertEqual(check_pty_result(result, max_cpu=0.5), [], result)

    def test_drive_pty_cli_cold_start(self):
        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(REPO_ROOT, "tools", "drive.py"),
                "pty",
                "--scenario",
                "full",
                "--size",
                "60x210",
                "--keys",
                r"/quit\r",
                "--check",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["exit_code"], 0)
        self.assertTrue(data["exited_alt_screen"])
        self.assertTrue(data["cursor_restored"])


if __name__ == "__main__":
    unittest.main()
