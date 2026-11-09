"""Create the private key shared by Odoo and the hosted agent runtime."""

from __future__ import annotations

import argparse
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlsplit


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".portauth/agent-runtime.env"))
    parser.add_argument("--public-url", default="https://demo.16-59-247-54.sslip.io")
    args = parser.parse_args(argv)
    public = urlsplit(args.public_url)
    if (public.scheme != "https" or not public.hostname or public.username or public.password
            or public.path not in {"", "/"} or public.query or public.fragment
            or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", public.netloc)
            or any(ch.isspace() for ch in args.public_url)):
        parser.error("--public-url must be a plain HTTPS origin")
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = secrets.token_urlsafe(48)
    body = ("PORTAUTH_AGENT_RUNTIME_KEY=" + key + "\n"
            "PORTAUTH_AGENT_RUNTIME_URL=http://host.docker.internal:8765/start\n"
            "PORTAUTH_AGENT_RUNTIME_PUBLIC_URL=https://" + public.netloc + "\n")
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(body)
    print("Created owner-only agent runtime configuration at " + args.output.as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
