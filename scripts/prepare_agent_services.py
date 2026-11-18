"""Split the private key bundle into role-owned service environments.

The generated directory is private and gitignored.  The public agent runtime
receives only ``client.env`` (service URLs and bearer tokens), never an agent
signing key.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
from pathlib import Path

from portauth_chain.keys import env_var


ROLES = ("coordinator", "procurement", "ap", "payments")
DELEGATING_ROLES = ("coordinator", "procurement", "ap")
PORTS = {"coordinator": 8771, "procurement": 8772, "ap": 8773, "payments": 8774}
LINE = re.compile(r"^export ([A-Z0-9_]+)='([A-Za-z0-9_-]+)'$")


def read_key_file(path):
    values = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        match = LINE.fullmatch(raw.strip())
        if not match:
            raise ValueError("private key file contains an unsupported line")
        name, value = match.groups()
        if name in values:
            raise ValueError("private key file contains a duplicate variable")
        values[name] = value
    missing = [env_var(role) for role in DELEGATING_ROLES if env_var(role) not in values]
    if missing:
        raise ValueError("private key file is missing delegating agent keys")
    return values


def read_odoo_agents(path):
    try:
        body = json.loads(Path(path).read_text(encoding="utf-8"))
        agents = body["agents"]
        keys = {role: agents[role]["api_key"] for role in ROLES}
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("Odoo agent credential file is missing or malformed") from None
    if any(not isinstance(value, str) or not value for value in keys.values()) or len(set(keys.values())) != 4:
        raise ValueError("Odoo agent credentials must be four distinct nonempty values")
    return keys


def prepare(key_file, output, agents_file=Path(".portauth/odoo-agents.json")):
    keys = read_key_file(key_file)
    odoo_keys = read_odoo_agents(agents_file)
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    client = []
    for role in ROLES:
        token = secrets.token_urlsafe(48)
        role_path = directory / f"{role}.env"
        lines = [f"PORTAUTH_AGENT_SERVICE_TOKEN={token}", f"PORTAUTH_AGENT_ODOO_KEY={odoo_keys[role]}"]
        if role in DELEGATING_ROLES:
            lines.insert(0, f"{env_var(role)}={keys[env_var(role)]}")
        role_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        role_path.chmod(0o600)
        prefix = "PORTAUTH_AGENT_" + role.upper()
        client.extend((f"export {prefix}_URL='http://127.0.0.1:{PORTS[role]}'",
                       f"export {prefix}_TOKEN='{token}'"))
    client_path = directory / "client.env"
    client.append("export PORTAUTH_AGENT_SERVICES_REQUIRED='1'")
    client_path.write_text("\n".join(client) + "\n", encoding="utf-8")
    client_path.chmod(0o600)
    return client_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", type=Path, default=Path(".portauth/keys.env"))
    parser.add_argument("--agents", type=Path, default=Path(".portauth/odoo-agents.json"))
    parser.add_argument("--output", type=Path, default=Path(".portauth/agents"))
    args = parser.parse_args(argv)
    try:
        path = prepare(args.keys, args.output, args.agents)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Wrote role-isolated agent service configuration to {path.parent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
