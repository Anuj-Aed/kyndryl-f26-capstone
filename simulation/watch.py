"""Serve only the public progress timeline, never runtime keys or native exports."""

from __future__ import annotations

import argparse
import json
import hmac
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


def _public_origin(value):
    if value is None:
        return None
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or value != f'https://{parsed.netloc}'):
        raise ValueError('public origin must be an exact https://host[:port] origin')
    return value


def start(directory: Path, port=0, *, step_control=None, public_origin=None):
    public_origin = _public_origin(public_origin)
    public_host = urlsplit(public_origin).netloc if public_origin else None

    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, status, body, mime='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value).encode())

        def control_origin(self):
            host = self.headers.get('Host', '')
            allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            if host in allowed:
                return 'http://' + host
            return public_origin if public_origin and host == public_host else None

        def do_POST(self):
            # This endpoint can release one waiting step only. It cannot submit
            # arbitrary actions, modify fixtures, or replay financial requests.
            if not step_control or self.path != '/control/next':
                self.send_json(404, {'error': 'not_found'})
                return
            origin = self.control_origin()
            if not origin or self.headers.get('Origin') != origin:
                self.send_json(403, {'error': 'origin_refused'})
                return
            try:
                self.connection.settimeout(3)
                if (len(self.headers.get_all('Content-Length', [])) != 1
                        or self.headers.get('Transfer-Encoding')
                        or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'):
                    raise ValueError
                size = int(self.headers['Content-Length'])
                if not 0 < size <= 2048:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if (not isinstance(body, dict) or set(body) not in ({'step_id', 'token'}, {'step_id', 'token', 'decision'})
                        or not isinstance(body['token'], str) or not isinstance(body['step_id'], str)):
                    raise ValueError
            except (ValueError, UnicodeError, RecursionError, TimeoutError):
                self.send_json(400, {'error': 'invalid_request'})
                return
            if not body['token'].isascii() or not hmac.compare_digest(body['token'], step_control.token):
                self.send_json(403, {'error': 'token_refused'})
                return
            status = step_control.decide(body['step_id'], body.get('decision', 'run'))
            self.send_json(status, {'accepted': status == 200})

        def do_GET(self):
            route = urlsplit(self.path).path
            if route == '/control':
                if step_control and not self.control_origin():
                    self.send_json(403, {'error': 'host_refused'})
                    return
                self.send_json(200, step_control.snapshot() if step_control else {'mode': 'automatic'})
                return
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
            self.send_bytes(200, body, mime)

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
    parser.add_argument("--public-origin", help="exact HTTPS origin permitted to operate guided controls through a local reverse proxy")
    args = parser.parse_args(argv)
    if not args.directory.is_dir():
        parser.error("run directory does not exist")
    try:
        server = start(args.directory, args.port, public_origin=args.public_origin)
    except ValueError as exc:
        parser.error(str(exc))
    location = args.public_origin or f"http://127.0.0.1:{server.server_port}"
    print_progress(f"Timeline: {location} — Ctrl+C to close")
    try:
        wait_for_interrupt()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
