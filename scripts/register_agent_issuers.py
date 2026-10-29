"""Development setup: trust the agent keys served by the guard-demo JWKS service."""

import json
import os
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from portauth_chain.profiles import AGENTS, OPERATIONS


def main():
    engine = os.environ.get("PORTAUTH_ENGINE_URL", "http://127.0.0.1:3200").rstrip("/")
    key = os.environ.get("PORTAUTH_ENGINE_KEY", "dev-engine-key-change-me")
    host = os.environ.get("PORTAUTH_AGENT_JWKS_URL", "http://agent-jwks:8080").rstrip("/")
    for name, agent_id in AGENTS.items():
        body = json.dumps({"issuerId": agent_id, "trustTier": 1, "trustedForPermissions": list(OPERATIONS),
                           "label": f"Buyer {name} (development)", "jwksUri": f"{host}/{name}.json",
                           "metadata": {"introspectionUrl": "http://portauth-issuer:3100/credentials/delegations/" + quote(agent_id, safe="") + "/introspect"}}).encode()
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        req = Request(engine + "/admin/issuers/" + quote(agent_id, safe=""), data=body, headers=headers, method="PUT")
        try:
            with urlopen(req, timeout=5):
                pass
        except HTTPError as exc:
            if exc.code != 404:
                raise
            with urlopen(Request(engine + "/admin/issuers", data=body, headers=headers, method="POST"), timeout=5):
                pass
        print("Registered development issuer:", name)


if __name__ == "__main__":
    main()
