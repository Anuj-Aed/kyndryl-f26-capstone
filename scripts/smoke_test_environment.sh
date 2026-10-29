#!/usr/bin/env bash
set -euo pipefail

readonly ODOO_DATABASE="portauth_test"
readonly SERVICES=(odoo-db odoo portauth-db portauth-issuer portauth-engine opa)

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${repository_root}"

# The test suite needs requirements.txt; prefer the project virtualenv when present.
test_python="python3"
[[ -x .venv/bin/python ]] && test_python=".venv/bin/python"
[[ -x .venv/Scripts/python.exe ]] && test_python=".venv/Scripts/python.exe"  # Windows venv layout

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

for service in "${SERVICES[@]}"; do
  container_id="$(docker compose ps -q "${service}")"
  [[ -n "${container_id}" ]] || fail "${service} is not running."
  state="$(docker inspect --format '{{.State.Status}}' "${container_id}")"
  health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "${container_id}")"
  [[ "${state}" == "running" ]] || fail "${service} state is ${state}."
  [[ "${health}" == "healthy" ]] || fail "${service} health is ${health}."
done
echo "PASS: all six Compose services are running and healthy."

curl --fail --silent --show-error http://localhost:8069/web/health >/dev/null
curl --fail --silent --show-error http://localhost:3100/health >/dev/null
curl --fail --silent --show-error http://localhost:3200/health >/dev/null
curl --fail --silent --show-error http://localhost:8181/health >/dev/null
echo "PASS: Odoo, issuer, engine, and OPA health endpoints responded."

opa_result="$(
  curl --fail --silent --show-error \
    -X POST http://localhost:8181/v1/data/portauth/reference/allow \
    -H "Content-Type: application/json" \
    -d '{
      "input": {
        "decision": "allow",
        "verification": {"valid": true},
        "permissionMatch": {"matched": true}
      }
    }'
)"
"${test_python}" -c \
  'import json, sys; result = json.loads(sys.argv[1]); assert result.get("result") is True, result' \
  "${opa_result}"
echo "PASS: mounted OPA reference policy returned allow=true for valid input."

docker compose exec -T odoo \
  odoo shell --database="${ODOO_DATABASE}" --db_host=odoo-db \
  --db_user=odoo --db_password=odoo --no-http \
  < scripts/verify_odoo_scenario.py

"${test_python}" -m unittest discover -s tests -v
echo "PASS: Python unit tests passed."
./scripts/test_odoo_module.sh
echo "PASS: portauth_odoo Odoo tests passed."

"${test_python}" scripts/live_portauth_smoke.py

echo "PASS: full environment smoke test completed successfully."
