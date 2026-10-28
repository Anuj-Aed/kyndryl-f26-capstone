import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from simulation.events import Events, private_json
from simulation.watch import start


class TimelineTests(unittest.TestCase):
    def test_progress_and_flush_before_close(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            output = io.StringIO()
            events = Events(path, output)
            self.addCleanup(events.close)
            events.emit("S01", "Caldwell / AP", "START", "Post the bill")
            rows = [json.loads(line) for line in (path / "events.jsonl").read_text().splitlines()]
            self.assertEqual(rows[0]["status"], "START")
            self.assertIn("Post the bill", output.getvalue())
            self.assertEqual(rows[0]["sequence"], 1)

    def test_http_server_serves_only_timeline_allowlist(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            events = Events(path, io.StringIO())
            self.addCleanup(events.close)
            events.emit("S01", "Caldwell / AP", "DENY", "Expected policy denial", decision_id="decision-1")
            private_json(path / "private" / "S01.json", {"api_key": "do-not-serve"})
            private_json(path / "evidence" / "S01.json", {"credentials": ["do-not-serve"]})
            server = start(path, 0)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_port}"
            with urlopen(base + "/events") as response:
                self.assertEqual(json.load(response)[0]["decision_id"], "decision-1")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            with urlopen(base + "/") as response:
                html = response.read().decode()
                self.assertIn("textContent", html)
                self.assertNotIn("innerHTML", html)
            for route in ("/private/S01.json", "/evidence/S01.json", "/events.jsonl", "/../private/S01.json", "/summary.md"):
                with self.subTest(route=route), self.assertRaises(HTTPError) as raised:
                    urlopen(base + route)
                self.assertEqual(raised.exception.code, 404)

    def test_incomplete_event_is_not_read_as_complete(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "events.jsonl").write_text('{"sequence":1}\n{"sequence":')
            server = start(path, 0)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            with urlopen(f"http://127.0.0.1:{server.server_port}/events") as response:
                self.assertEqual(json.load(response), [{"sequence": 1}])
