"""Private launch API and public read-only timeline for hosted agent UAT runs."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from jwt import PyJWTError

from simulation.clients import LiveBackend
from simulation.events import Events
from simulation.validate import Dataset
from portauth_chain.tokens import decode_unverified

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / ".portauth" / "agent-runs"


class AgentRunManager:
    def __init__(self, *, environ=None, output=DEFAULT_OUTPUT):
        self.environ = os.environ if environ is None else environ
        self.output = Path(output)
        self.lock = threading.Lock()
        self.active = None
        self.thread = None

    def snapshot(self):
        with self.lock:
            return {key: self.active[key] for key in ("run_id", "goal", "status", "started_at") } if self.active else {
                "run_id": "", "goal": "", "status": "idle", "started_at": ""}

    def current_directory(self):
        with self.lock:
            return self.active.get("directory") if self.active else None

    def start(self, credential_id, credential, goal):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return None
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            run_id = f"uat-agent-{stamp}-{uuid4().hex[:8]}"
            directory = self.output / run_id
            directory.mkdir(parents=True, mode=0o700)
            self.active = {"run_id": run_id, "goal": goal, "status": "starting",
                           "started_at": datetime.now(timezone.utc).isoformat(),
                           "directory": directory, "credential_id": credential_id}
            self.thread = threading.Thread(
                target=self._run, args=(run_id, directory, credential_id, credential, goal),
                name="portauth-agent-" + run_id, daemon=True)
            self.thread.start()
            return run_id

    def _run(self, run_id, directory, credential_id, credential, goal):
        from simulation.offer_demo import run_offer_demo

        events = Events(directory)
        with self.lock:
            if self.active and self.active["run_id"] == run_id:
                self.active["status"] = "running"
        try:
            code = run_offer_demo(
                Dataset(), "S01", directory, LiveBackend(environ=self.environ), events,
                self.environ, None, root_credential=credential, goal=goal)
            status = "complete" if code == 0 else "needs_attention"
        except Exception as exc:
            # Do not surface exception text: it may contain provider request data.
            events.emit("S01", "Agent runtime", "ERROR",
                        "The replenishment run could not finish (%s). Review the private service logs." % type(exc).__name__)
            status = "needs_attention"
        finally:
            events.close()
        with self.lock:
            if self.active and self.active["run_id"] == run_id:
                self.active.update(status=status, credential_id=credential_id)


def create_server(manager, *, bind="127.0.0.1", port=8765, api_key=None):
    key = api_key if api_key is not None else manager.environ.get("PORTAUTH_AGENT_RUNTIME_KEY", "")
    if not isinstance(key, str) or len(key) < 32:
        raise ValueError("PORTAUTH_AGENT_RUNTIME_KEY must contain at least 32 characters")

    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value).encode("utf-8"))

        def do_POST(self):
            if self.path != "/start":
                self.send_json(404, {"error": "not_found"})
                return
            authorization = self.headers.get("Authorization", "")
            supplied = authorization[7:] if authorization.startswith("Bearer ") else ""
            if not supplied or not hmac.compare_digest(key, supplied):
                self.send_json(403, {"error": "unauthorized"})
                return
            try:
                self.connection.settimeout(3)
                if (len(self.headers.get_all("Content-Length", [])) != 1 or self.headers.get("Transfer-Encoding")
                        or self.headers.get("Content-Type", "").split(";")[0] != "application/json"):
                    raise ValueError
                size = int(self.headers["Content-Length"])
                if not 1 <= size <= 40_000:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict) or set(body) != {"credential_id", "credential", "goal"}:
                    raise ValueError
                credential_id, credential, goal = body["credential_id"], body["credential"], body["goal"]
                if (not isinstance(credential_id, str) or not re.fullmatch(r"urn:uuid:[0-9a-fA-F-]{36}", credential_id)
                        or not isinstance(credential, str) or not 1 <= len(credential) <= 32768
                        or credential.count(".") != 2 or not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 240):
                    raise ValueError
                if decode_unverified(credential).get("jti") != credential_id:
                    raise ValueError
            except (ValueError, UnicodeError, RecursionError, TimeoutError, PyJWTError):
                self.send_json(400, {"error": "invalid_request"})
                return
            run_id = manager.start(credential_id, credential, goal.strip())
            if not run_id:
                self.send_json(409, {"error": "run_in_progress"})
                return
            self.send_json(202, {"accepted": True, "run_id": run_id})

        def do_GET(self):
            route = self.path.split("?", 1)[0]
            if route == "/health":
                self.send_json(200, {"status": "ok"})
            elif route == "/":
                body = Path(__file__).with_name("dashboard.html").read_bytes()
                self.send_bytes(200, body, "text/html; charset=utf-8")
            elif route == "/events":
                directory = manager.current_directory()
                path = directory / "events.jsonl" if directory else None
                raw = path.read_text(encoding="utf-8") if path and path.exists() else ""
                lines = raw.split("\n")[:-1]
                events = [json.loads(line) for line in lines if line]
                self.send_json(200, events)
            elif route == "/status":
                self.send_json(200, manager.snapshot())
            elif route == "/control":
                self.send_json(200, {"mode": "automatic", "phase": manager.snapshot()["status"]})
            else:
                self.send_json(404, {"error": "not_found"})

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer((bind, port), Handler)
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default=os.environ.get("PORTAUTH_AGENT_RUNTIME_BIND", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    manager = AgentRunManager(output=args.output)
    server = create_server(manager, bind=args.bind, port=args.port)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
