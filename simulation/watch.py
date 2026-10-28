"""Serve only the public progress timeline, never runtime keys or native exports."""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from simulation.events import print_progress


def wait_for_interrupt():
    """Return to Python regularly so Ctrl+C is handled on Windows too."""
    tick = threading.Event()
    while True:
        # An indefinite Event.wait can suppress SIGINT on Windows/Python 3.10.
        tick.wait(timeout=0.5)


def start(directory: Path, port=0):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = urlsplit(self.path).path
            if route == "/":
                body = Path(__file__).with_name("dashboard.html").read_bytes()
                mime = "text/html; charset=utf-8"
            elif route == "/events":
                path = directory / "events.jsonl"
                # Read only complete flushed lines while the runner appends.
                raw = path.read_text(encoding="utf-8") if path.exists() else ""
                lines = raw.split("\n")[:-1]
                body = json.dumps([json.loads(line) for line in lines if line]).encode()
                mime = "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if not args.directory.is_dir():
        parser.error("run directory does not exist")
    server = start(args.directory, args.port)
    print_progress(f"Timeline: http://127.0.0.1:{server.server_port} — Ctrl+C to close")
    try:
        wait_for_interrupt()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
