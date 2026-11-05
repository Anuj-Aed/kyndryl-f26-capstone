"""Create the owner-only Caddy environment from existing UAT credentials."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("credentials", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"refusing to replace existing proxy environment: {args.output}")
    credentials = json.loads(args.credentials.read_text(encoding="utf-8"))
    password = credentials["users"]["approver"]["password"]
    result = subprocess.run(
        ["docker", "run", "--rm", "caddy:2.10.2-alpine", "caddy", "hash-password", "--plaintext", password],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    value = result.stdout.strip()
    if not value.startswith(("$2a$", "$2b$", "$2y$")):
        raise RuntimeError("Caddy returned an unexpected password hash")
    # Compose interpolates dollar-prefixed text in env files. Doubling each
    # dollar preserves the bcrypt hash passed to the Caddy container.
    compose_value = value.replace("$", "$$")
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(f"DEMO_GATE_HASH={compose_value}\n")
    print(f"Generated owner-only proxy environment at {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
