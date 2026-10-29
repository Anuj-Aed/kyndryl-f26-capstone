#!/usr/bin/env bash
set -euo pipefail

# Resolve the virtualenv from the repository root without changing the caller's
# directory, which relative PORTAUTH_CREDENTIAL_FILE values depend on.
repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -n "${PORTAUTH_PYTHON:-}" ]]; then
  test_python="$PORTAUTH_PYTHON"
elif [[ -x "${repository_root}/.venv/bin/python" ]]; then
  test_python="${repository_root}/.venv/bin/python"
elif [[ -x "${repository_root}/.venv/Scripts/python.exe" ]]; then
  test_python="${repository_root}/.venv/Scripts/python.exe"
else
  test_python="python3"
fi

ISSUER_URL="${PORTAUTH_ISSUER_URL:-http://localhost:3100}"
ENGINE_URL="${PORTAUTH_ENGINE_URL:-http://localhost:3200}"
ISSUER_KEY="${PORTAUTH_ISSUER_KEY:-dev-issuer-key-change-me}"
ENGINE_KEY="${PORTAUTH_ENGINE_KEY:-dev-engine-key-change-me}"
CREDENTIAL_FILE="${PORTAUTH_CREDENTIAL_FILE:-.portauth/demo-credential.jwt}"

# PortAuth's Compose issuer signs with this internal identity. The engine must
# trust that exact issuer and must fetch JWKS over the Compose network.
ISSUER_ID="http://portauth-issuer:3100"
ISSUER_JWKS_URI="http://portauth-issuer:3100/.well-known/jwks.json"
ENCODED_ISSUER_ID="http%3A%2F%2Fportauth-issuer%3A3100"

curl --fail --silent --show-error "$ISSUER_URL/health" >/dev/null
curl --fail --silent --show-error "$ENGINE_URL/health" >/dev/null

issuer_payload='{
  "issuerId": "'"$ISSUER_ID"'",
  "trustTier": 1,
  "trustedForPermissions": ["purchase_order:substitute"],
  "label": "Agentic Procurement prototype issuer",
  "jwksUri": "'"$ISSUER_JWKS_URI"'"
}'

if curl --fail --silent --show-error \
  -X PUT "$ENGINE_URL/admin/issuers/$ENCODED_ISSUER_ID" \
  -H "Authorization: Bearer $ENGINE_KEY" \
  -H "Content-Type: application/json" \
  -d "$issuer_payload" >/dev/null 2>&1; then
  echo "Updated the existing trusted issuer registration."
else
  curl --fail --silent --show-error \
    -X POST "$ENGINE_URL/admin/issuers" \
    -H "Authorization: Bearer $ENGINE_KEY" \
    -H "Content-Type: application/json" \
    -d "$issuer_payload" >/dev/null
  echo "Registered the PortAuth issuer as trusted."
fi

credential_dir="$(dirname "$CREDENTIAL_FILE")"
mkdir -p "$credential_dir"
credential_temp="$(mktemp "${credential_dir}/.demo-credential.XXXXXX")"
chmod 600 "$credential_temp"
cleanup_credential_temp() {
  rm -f "$credential_temp"
}
trap cleanup_credential_temp EXIT

curl --fail --silent --show-error \
  -X POST "$ISSUER_URL/credentials/issue" \
  -H "Authorization: Bearer $ISSUER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "agentId": "agent:procurement-demo-001",
    "permissions": ["purchase_order:substitute"],
    "constraints": [
      {
        "type": "NumericLimitConstraint",
        "field": "proposedPrice",
        "operator": "lte",
        "value": 100,
        "currency": "USD"
      }
    ]
  }' |
  "$test_python" -c 'import json, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.load(sys.stdin)["credential"] + "\n", encoding="utf-8")' "$credential_temp"

mv -f "$credential_temp" "$CREDENTIAL_FILE"
trap - EXIT

echo "Issued a credential limited to proposedPrice <= 100 USD."
echo "Credential saved to $CREDENTIAL_FILE (mode 600)."
