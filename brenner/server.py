"""Brenner business endpoints plus authenticated setup/native evidence access."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from brenner.receiver import Receiver
from brenner import admin_api
from portauth_chain.header import decode_chain


def make_server(receiver, host="127.0.0.1", port=3300):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never log chains, request bodies, or credential-bearing errors.

        def send_json(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.send_json(200 if self.path == "/health" else 404,
                           {"status": "ok", "extensionVersion": "1", "capabilities": ["supplier_receiver", "native_evidence", "state_snapshot", "isolated_seed"]}
                           if self.path == "/health" else {"error": "not_found"})

        def do_POST(self):
            self.connection.settimeout(5)
            if self.path in admin_api.ROUTES:
                try:
                    if len(self.headers.get_all("Authorization", [])) != 1 or len(self.headers.get_all("Content-Length", [])) != 1:
                        raise ValueError
                    size = int(self.headers["Content-Length"])
                    if not 0 < size <= 131072 or self.headers.get("Transfer-Encoding"):
                        raise ValueError
                    body = json.loads(self.rfile.read(size))
                except (ValueError, UnicodeError, TimeoutError, RecursionError):
                    self.send_json(400, {"error": "invalid_request"})
                    return
                self.send_json(*admin_api.handle(receiver, self.path, body, self.headers.get("Authorization")))
                return
            if self.path not in {"/order/check", "/order/accept", "/remittance"}:
                self.send_json(404, {"error": "not_found"})
                return
            try:
                for name in ("Content-Length", "X-PortAuth-Chain", "Idempotency-Key"):
                    if len(self.headers.get_all(name, [])) != 1:
                        raise ValueError
                size = int(self.headers["Content-Length"])
                raw_chain = self.headers["X-PortAuth-Chain"]
                if not 0 < size <= 16384 or len(raw_chain) > 32768 or self.headers.get("Transfer-Encoding"):
                    raise ValueError
                chain = decode_chain(raw_chain)
                body = json.loads(self.rfile.read(size))
            except (ValueError, UnicodeError, TimeoutError, RecursionError):
                self.send_json(403, {"status": "DENY", "constraint": "invalid_request", "outcome": "denied"})
                return
            try:
                status, response = receiver.handle(self.path, body, chain, self.headers["Idempotency-Key"])
            except Exception:
                self.send_json(503, {"status": "ERROR", "constraint": "receiver_unavailable", "outcome": "not_committed"})
                return
            self.send_json(status, response)

    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3300)
    args = parser.parse_args()
    root_kid = os.environ.get("BRENNER_ROOT_KID")
    root_file = os.environ.get("BRENNER_ROOT_JWKS_FILE")
    if root_file:
        with open(root_file, encoding="utf-8") as stream:
            root_kid = json.load(stream)["keys"][0]["kid"]
    receiver = Receiver(os.environ.get("BRENNER_STATE_DB", ".portauth/brenner/supplier.db"),
                        engine_url=os.environ.get("BRENNER_ENGINE_URL", "http://127.0.0.1:3400"),
                        root_kid=root_kid)
    server = make_server(receiver, args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
