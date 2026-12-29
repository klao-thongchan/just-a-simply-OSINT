#!/usr/bin/env python3
"""Unit tests for tools/check.py static AST rules."""
from __future__ import annotations

import os
import unittest

from tools.check import check_repo, check_source

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


class TestStaticChecker(unittest.TestCase):
    def test_repo_has_zero_violations(self):
        self.assertEqual(check_repo(REPO_ROOT), [])

    def test_non_stdlib_import_flagged(self):
        violations = check_source("import requests\n", "feeds.py", runtime=True)
        self.assertTrue(any("[stdlib-only]" in v for v in violations), violations)
        violations2 = check_source("from httpx import get\n", "tests/example.py", runtime=False)
        self.assertTrue(any("[stdlib-only]" in v for v in violations2), violations2)

    def test_tls_bypass_flagged(self):
        src = "import ssl\nctx = ssl._create_unverified_context()\n"
        violations = check_source(src, "feeds.py", runtime=True)
        self.assertTrue(any("[no-tls-bypass]" in v for v in violations), violations)

        src2 = "import ssl\nmode = ssl.CERT_NONE\n"
        violations2 = check_source(src2, "tools/example.py", runtime=False)
        self.assertTrue(any("[no-tls-bypass]" in v for v in violations2), violations2)

    def test_subprocess_outside_allowlist_flagged(self):
        bad = "import subprocess\ndef bad():\n    subprocess.run(['ls'])\n"
        violations = check_source(bad, "feeds.py", runtime=True)
        self.assertTrue(any("[subprocess-allowlist]" in v for v in violations), violations)

        bad_os = "import os\ndef bad():\n    os.system('echo hi')\n"
        violations_os = check_source(bad_os, "watchboard.py", runtime=True)
        self.assertTrue(any("[subprocess-allowlist]" in v for v in violations_os), violations_os)

        bad_alias = "from subprocess import Popen\ndef bad():\n    Popen(['ls'])\n"
        violations_alias = check_source(bad_alias, "layout.py", runtime=True)
        self.assertTrue(any("[subprocess-allowlist]" in v for v in violations_alias), violations_alias)

        ok = "import subprocess\ndef _run_readonly(argv):\n    return subprocess.run(argv)\n"
        self.assertEqual(check_source(ok, "feeds.py", runtime=True), [])

        ok_watchboard = (
            "import subprocess\ndef _run_macos_fullscreen_script(script):\n"
            "    return subprocess.run(['/usr/bin/osascript', '-e', script])\n"
        )
        self.assertEqual(check_source(ok_watchboard, "watchboard.py", runtime=True), [])

        bad_watchboard = "import subprocess\ndef other():\n    return subprocess.run(['ls'])\n"
        self.assertTrue(
            any("[subprocess-allowlist]" in v for v in check_source(bad_watchboard, "watchboard.py", runtime=True))
        )

    def test_urlopen_outside_fetch_json_flagged(self):
        bad = "from urllib.request import urlopen\ndef other():\n    return urlopen('https://example.com')\n"
        violations = check_source(bad, "feeds.py", runtime=True)
        self.assertTrue(any("[single-http-boundary]" in v for v in violations), violations)

        ok = "from urllib.request import urlopen\ndef fetch_json(url):\n    return urlopen(url)\n"
        self.assertEqual(check_source(ok, "feeds.py", runtime=True), [])

    def test_broad_except_flagged_outside_spawn_job(self):
        bad_bare = "try:\n    x = 1\nexcept:\n    pass\n"
        self.assertTrue(any("[no-broad-except]" in v for v in check_source(bad_bare, "feeds.py", runtime=True)))

        bad_exc = "try:\n    x = 1\nexcept Exception:\n    pass\n"
        self.assertTrue(any("[no-broad-except]" in v for v in check_source(bad_exc, "layout.py", runtime=True)))

        ok = "def _spawn_job():\n    def runner():\n        try:\n            return 1\n        except Exception:\n            return None\n"
        self.assertEqual(check_source(ok, "watchboard.py", runtime=True), [])

    def test_hardcoded_version_default_flagged(self):
        bad = 'def fetch_foo(version: str = "0.1.0"):\n    return version\n'
        violations = check_source(bad, "feeds.py", runtime=True)
        self.assertTrue(any("[no-hardcoded-version]" in v for v in violations), violations)

        ok = "VERSION = '0.2.0'\ndef fetch_foo(version: str = VERSION):\n    return version\n"
        self.assertEqual(check_source(ok, "feeds.py", runtime=True), [])

    def test_bright_curses_attr_flagged(self):
        bad = "import curses\nstyle = curses.A_BLINK\n"
        violations = check_source(bad, "watchboard.py", runtime=True)
        self.assertTrue(any("[no-bright-curses]" in v for v in violations), violations)

    def test_time_sleep_flagged(self):
        bad = "import time\ndef loop():\n    time.sleep(0.1)\n"
        violations = check_source(bad, "watchboard.py", runtime=True)
        self.assertTrue(any("[no-sleep]" in v for v in violations), violations)

        bad_from = "from time import sleep\ndef loop():\n    sleep(1)\n"
        violations_from = check_source(bad_from, "feeds.py", runtime=True)
        self.assertTrue(any("[no-sleep]" in v for v in violations_from), violations_from)


if __name__ == "__main__":
    unittest.main()
