"""Exercise Windows failure modes on every CI platform, without masking them via UTF-8 mode."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from simulation.events import Events, print_progress
from simulation.run import main
from simulation.tests.support import ServiceDouble
from simulation.tests.provider_support import install_bill_profile_double


class PortabilityTests(unittest.TestCase):
    def setUp(self):
        install_bill_profile_double(self)
        self.temp = tempfile.TemporaryDirectory(prefix="MVP demo ")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "Caldwell 财务"
        self.directory.mkdir()

    def test_strict_windows_console_keeps_unicode_in_event_file(self):
        raw = io.BytesIO()
        with io.TextIOWrapper(raw, encoding="cp1252", errors="strict") as console:
            events = Events(self.directory, console)
            try:
                events.emit("S01", "Caldwell → Brenner", "HANDOFF", "Procurement → AP: 财务")
            finally:
                events.close()
            text = raw.getvalue().decode("cp1252")
            self.assertIn("\\u2192", text)
            self.assertIn("\\u8d22", text)
        recorded = json.loads((self.directory / "events.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(recorded["role"], "Caldwell → Brenner")
        self.assertIn("财务", recorded["message"])

    def test_utf8_console_preserves_original_characters(self):
        raw = io.BytesIO()
        with io.TextIOWrapper(raw, encoding="utf-8", errors="strict") as console:
            print_progress("Caldwell → Brenner: 财务", console)
            self.assertIn("→", raw.getvalue().decode("utf-8"))

    def test_full_suite_with_legacy_console_and_unicode_output_path(self):
        backend = ServiceDouble()
        raw = io.BytesIO()
        with io.TextIOWrapper(raw, encoding="cp1252", errors="strict") as console:
            code = main(["--output", str(self.directory), "--run-id", "windows-console", "--suite", "full"],
                        backend=backend, environ=backend.environ, stream=console)
            text = raw.getvalue().decode("cp1252")
        self.assertEqual(code, 0, text)
        summary = json.loads((self.directory / "windows-console" / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["passed"], 8)
        markdown = (self.directory / "windows-console" / "summary.md").read_text(encoding="utf-8")
        self.assertIn("Caldwell × Brenner", markdown)

    def test_startup_error_with_unicode_path_does_not_fail_to_print(self):
        (self.directory / "existing").mkdir()
        raw = io.BytesIO()
        with io.TextIOWrapper(raw, encoding="ascii", errors="strict") as console:
            code = main(["--output", str(self.directory), "--run-id", "existing"], stream=console)
            text = raw.getvalue().decode("ascii")
        self.assertEqual(code, 2)
        self.assertIn("Cannot start simulation", text)

    def test_windows_device_names_rejected_on_every_platform(self):
        before = set(self.directory.iterdir())
        for name in ("CON", "nul", "PRN", "aux", "COM1", "lpt9"):
            with self.subTest(name=name), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                main(["--output", str(self.directory), "--run-id", name])
            self.assertEqual(raised.exception.code, 2)
            # Do not stat a device alias on Windows: it may "exist" without a file.
            self.assertEqual(set(self.directory.iterdir()), before)
