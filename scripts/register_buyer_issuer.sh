#!/usr/bin/env bash
# Register the PortAuth issuer, signing as the buyer, as trusted for every
# operation in the buyer root profile (portauth_chain/profiles.py OPERATIONS).
set -euo pipefail

ENGINE_URL="${PORTAUTH_ENGINE_URL:-http://127.0.0.1:3200}"
ENGINE_KEY="${PORTAUTH_ENGINE_KEY:-dev-engine-key-change-me}"
ISSUER_ID="http://portauth-issuer:3100"
ENCODED_ISSUER_ID="http%3A%2F%2Fportauth-issuer%3A3100"

curl --fail --silent --show-error "$ENGINE_URL/health" >/dev/null

payload='{
  "issuerId": "'"$ISSUER_ID"'",
  "trustTier": 1,
  "trustedForPermissions": [
    "purchase_order:substitute",
    "purchase_order:write_line",
    "vendor_bill:post",
    "vendor_payment:register",
    "vendor_order:submit",
    "vendor_remittance:send"
  ],
  "label": "Buyer issuer",
  "jwksUri": "'"$ISSUER_ID"'/.well-known/jwks.json"
}'

if curl --fail --silent --show-error -X PUT "$ENGINE_URL/admin/issuers/$ENCODED_ISSUER_ID" \
  -H "Authorization: Bearer $ENGINE_KEY" -H "Content-Type: application/json" \
  -d "$payload" >/dev/null 2>&1; then
  echo "Updated the buyer issuer registration."
else
  curl --fail --silent --show-error -X POST "$ENGINE_URL/admin/issuers" \
    -H "Authorization: Bearer $ENGINE_KEY" -H "Content-Type: application/json" \
    -d "$payload" >/dev/null
  echo "Registered the buyer issuer as trusted."
fi
