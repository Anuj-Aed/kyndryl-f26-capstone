"""Generate owner-only credentials for the hosted UAT role accounts."""

from __future__ import annotations

import argparse
import json
import os
import secrets
from pathlib import Path


ROLE_LOGINS = {
    "credential_admin": "uat.credential.admin",
    "approver": "uat.approver",
    "auditor": "uat.auditor",
    "controller": "uat.controller",
    "ordinary": "uat.ordinary",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    path = args.path
    if path.exists():
        raise SystemExit(f"refusing to replace existing credential file: {path}")
    payload = {
        "database": {"caldwell": "portauth_test", "brenner": "brenner_trial"},
        "admin": {"login": "admin", "password": secrets.token_urlsafe(24)},
        "users": {
            role: {"login": login, "password": login}
            for role, login in ROLE_LOGINS.items()
        },
    }
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")
    print(f"Generated owner-only UAT credentials at {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
