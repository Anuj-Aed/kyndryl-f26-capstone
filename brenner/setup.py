"""Brenner-only trust setup; never issues, registers, or revokes credentials."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from jwt.algorithms import ECAlgorithm
from portauth_chain.profiles import AGENTS, BUYER_ISSUER_ID, OPERATIONS

SIGNERS = ("buyer_issuer", "coordinator", "procurement", "ap")


def public_snapshot(jwks):
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list) or len(jwks["keys"]) != 1:
        raise ValueError("explicitly approve exactly one public signing key per identity")
    key = jwks["keys"][0]
    if (not isinstance(key, dict) or set(key) - {"kty", "crv", "x", "y", "kid", "alg", "use"}
            or key.get("kty") != "EC" or key.get("crv") != "P-256"
            or not isinstance(key.get("kid"), str) or not key["kid"]
            or key.get("alg", "ES256") != "ES256" or key.get("use", "sig") != "sig"):
        raise ValueError("only a public ES256 signing key is permitted")
    ECAlgorithm.from_jwk(json.dumps(key))
    return {"keys": [dict(key)]}


def trust_entries():
    return [dict(issuerId=BUYER_ISSUER_ID if name == "buyer_issuer" else AGENTS[name],
                 trustTier=1, trustedForPermissions=list(OPERATIONS), label="Brenner approved Caldwell " + name,
                 jwksUri=f"http://brenner-jwks:8080/{name}.json",
                 metadata={} if name == "buyer_issuer" else {"introspectionUrl": "http://portauth-issuer:3100/credentials/delegations/" + quote(AGENTS[name], safe="") + "/introspect"}) for name in SIGNERS]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="reviewed public-only JWKS directory")
    parser.add_argument("--output", type=Path, default=Path(".portauth/brenner/jwks"))
    parser.add_argument("--register", action="store_true", help="replace ONLY Brenner's trust registry on 127.0.0.1:3400")
    args = parser.parse_args(argv)
    # The real issuer signs roots; the offline fixture buyer key is unrelated.
    issuer = os.environ.get("PORTAUTH_ISSUER_URL", "http://127.0.0.1:3100").rstrip("/")
    with urlopen(issuer + "/.well-known/jwks.json", timeout=5) as response:
        live_root_jwks = json.load(response)
    snapshots = {name: public_snapshot(json.loads((args.source / (name + ".json")).read_text())) for name in SIGNERS}
    snapshots["buyer_issuer"] = public_snapshot(live_root_jwks)
    args.output.mkdir(parents=True, exist_ok=True)
    args.output.chmod(0o755)
    for name, jwks in snapshots.items():
        target = args.output / (name + ".json")
        target.write_text(json.dumps(jwks) + "\n", encoding="utf-8")
        target.chmod(0o644)
    print("Set BRENNER_ROOT_KID=" + snapshots["buyer_issuer"]["keys"][0]["kid"])
    if args.register:
        headers = {"Authorization": "Bearer " + os.environ.get("BRENNER_ENGINE_ADMIN_KEY", "brenner-admin-dev-only"),
                   "Content-Type": "application/json"}
        base = os.environ.get("PORTAUTH_BRENNER_ENGINE_URL", "http://127.0.0.1:3400").rstrip("/") + "/admin/issuers"
        with urlopen(Request(base, headers=headers), timeout=5) as response:
            existing = json.load(response)["issuers"]
        # Recreate rows so no old per-issuer fail-open/revocation-disabled override survives.
        for row in existing:
            with urlopen(Request(base + "/" + quote(row["issuer_id"], safe=""), headers=headers, method="DELETE"), timeout=5):
                pass
        for row in trust_entries():
            with urlopen(Request(base, data=json.dumps(row).encode(), headers=headers, method="POST"), timeout=5):
                pass
        print("Brenner trust configured. Restart brenner-engine to clear any old JWKS cache.")


if __name__ == "__main__":
    main()
