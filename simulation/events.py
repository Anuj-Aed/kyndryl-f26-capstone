"""Flush progress immediately to the terminal and the browser timeline."""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path


def print_progress(message: str, stream=None):
    """Keep strict legacy Windows consoles/pipes from aborting a company task.

    Preserve Unicode in UTF-8 files and capable terminals. Only the console's
    unrepresentable characters are escaped; do not reconfigure global stdout.
    """
    target = stream if stream is not None else sys.stdout
    encoding = getattr(target, "encoding", None)
    if encoding:
        message = message.encode(encoding, errors="backslashreplace").decode(encoding)
    print(message, file=target, flush=True)


def private_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
    temporary.replace(path)
    path.chmod(0o600)


class Events:
    def __init__(self, directory: Path, stream=None):
        self.directory = directory
        self.stream = stream if stream is not None else sys.stdout
        self.started = datetime.now(timezone.utc)
        self.lock = threading.Lock()
        self.sequence = 0
        self.colors = bool(getattr(self.stream, "isatty", lambda: False)()) and "NO_COLOR" not in os.environ
        self._file = os.fdopen(os.open(directory / "events.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8")

    def emit(self, scenario, role, status, message, **fields):
        # Callers pass selected business fields only, never HTTP bodies/headers.
        with self.lock:
            self.sequence += 1
            now = datetime.now(timezone.utc)
            event = {"sequence": self.sequence, "time": now.isoformat(timespec="milliseconds"),
                     "elapsed_seconds": round((now - self.started).total_seconds(), 3),
                     "scenario": scenario, "role": role, "status": status, "message": message, **fields}
            self._file.write(json.dumps(event) + "\n")
            self._file.flush()
            stamp = now.astimezone().strftime("%H:%M:%S")
            label = f"{status:<9}"
            color = {"PERMIT": "32", "PASS": "32", "DENY": "33", "FAIL": "31", "ERROR": "31", "START": "36"}.get(status)
            if self.colors and color:
                label = f"\033[{color}m{label}\033[0m"
            ids = "".join(f" {key}={fields[key]}" for key in ("decision_id", "audit_record_id") if fields.get(key))
            print_progress(f"{stamp} +{event['elapsed_seconds']:6.1f}s [{scenario or 'RUN':>3}] {role:<23} {label} {message}{ids}", self.stream)

    def close(self):
        self._file.close()
