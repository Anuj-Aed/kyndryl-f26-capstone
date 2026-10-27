#!/usr/bin/env bash
# Requires the normal stack and portauth_odoo installed. Development credentials only.
set -euo pipefail
repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${repository_root}"
if [[ -n "${PORTAUTH_PYTHON:-}" ]]; then
  test_python="$PORTAUTH_PYTHON"
elif [[ -x .venv/bin/python ]]; then
  test_python=".venv/bin/python"
elif [[ -x .venv/Scripts/python.exe ]]; then
  test_python=".venv/Scripts/python.exe"
else
  test_python="python3"
fi
database="${PORTAUTH_ODOO_DATABASE:-portauth_test}"
umask 077
mkdir -p .portauth
scenario_temp="$(mktemp .portauth/.scenario.XXXXXX)"
trap 'rm -f "$scenario_temp"' EXIT
docker compose exec -T odoo odoo shell --database="$database" \
  --db_host=odoo-db --db_user=odoo --db_password=odoo --no-http \
  < scripts/prepare_guard_scenario.py > "$scenario_temp"
"$test_python" -m json.tool "$scenario_temp" >/dev/null
mv "$scenario_temp" .portauth/odoo-scenario.json
trap - EXIT
if [[ ! -f .portauth/keys.env ]]; then
  "$test_python" -m portauth_chain.keys generate
fi
source .portauth/keys.env
# Also support keys generated earlier under a restrictive umask. Only public
# JWKS files are shared with the service; private keys and scenario stay 0600.
chmod 755 .portauth/jwks
for name in buyer_issuer coordinator procurement ap payments; do
  chmod 644 ".portauth/jwks/$name.json"
done
docker compose --profile guard-demo up -d --no-build --wait --wait-timeout 30 agent-jwks
bash scripts/register_buyer_issuer.sh
"$test_python" -m scripts.register_agent_issuers
"$test_python" -m portauth_chain.issue_root --context-file .portauth/odoo-scenario.json --out .portauth/odoo-root.jwt
echo "Guard demo ready. Source .portauth/keys.env, then run: $test_python -m scripts.live_guard_smoke"
