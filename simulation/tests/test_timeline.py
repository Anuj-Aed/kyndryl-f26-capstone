import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import call, patch

from simulation.events import Events, private_json
from simulation.watch import start, wait_for_interrupt


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="timeline demo ")
        # Cleanup runs LIFO: stop HTTP readers, close the log, THEN remove files.
        # Unix permits unlinking an open file; Windows correctly refuses it.
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def make_events(self):
        events = Events(self.path, io.StringIO())
        self.addCleanup(events.close)
        return events

    def start_server(self):
        server = start(self.path, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_progress_and_flush_before_close(self):
        events = self.make_events()
        events.emit("S01", "Caldwell / AP", "START", "Post the bill")
        rows = [json.loads(line) for line in (self.path / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[0]["status"], "START")
        self.assertIn("Post the bill", events.stream.getvalue())
        self.assertEqual(rows[0]["sequence"], 1)

    def test_http_server_serves_only_timeline_allowlist(self):
        events = self.make_events()
        events.emit("S01", "Caldwell / AP", "DENY", "Expected policy denial", decision_id="decision-1")
        private_json(self.path / "private" / "S01.json", {"api_key": "do-not-serve"})
        private_json(self.path / "evidence" / "S01.json", {"credentials": ["do-not-serve"]})
        base = self.start_server()
        with urlopen(base + "/events", timeout=5) as response:
            self.assertEqual(json.load(response)[0]["decision_id"], "decision-1")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        with urlopen(base + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
            self.assertIn("textContent", html)
            self.assertNotIn("innerHTML", html)
        for route in ("/private/S01.json", "/evidence/S01.json", "/events.jsonl", "/../private/S01.json", "/summary.md"):
            with self.subTest(route=route), self.assertRaises(HTTPError) as raised:
                urlopen(base + route, timeout=5)
            try:
                self.assertEqual(raised.exception.code, 404)
            finally:
                raised.exception.close()

    def test_incomplete_event_is_not_read_as_complete(self):
        (self.path / "events.jsonl").write_text('{"sequence":1}\n{"sequence":', encoding="utf-8")
        base = self.start_server()
        with urlopen(base + "/events", timeout=5) as response:
            self.assertEqual(json.load(response), [{"sequence": 1}])

    def test_private_json_can_replace_an_existing_report(self):
        path = self.path / "summary.json"
        private_json(path, {"passed": 1})
        private_json(path, {"passed": 2})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"passed": 2})
        self.assertFalse(path.with_suffix(".json.tmp").exists())

    def test_watch_uses_bounded_waits_until_keyboard_interrupt(self):
        with patch("simulation.watch.threading.Event") as event:
            event.return_value.wait.side_effect = [False, KeyboardInterrupt()]
            with self.assertRaises(KeyboardInterrupt):
                wait_for_interrupt()
        self.assertEqual(event.return_value.wait.call_args_list, [call(timeout=0.5), call(timeout=0.5)])
