#!/usr/bin/env bash
# Requires the normal stack and portauth_odoo (>= 19.0.1.3.0) installed. Development credentials only.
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
seed_temp="$(mktemp .portauth/.agents.XXXXXX)"
trap 'rm -f "$seed_temp"' EXIT
docker compose exec -T odoo odoo shell --database="$database" \
  --db_host=odoo-db --db_user=odoo --db_password=odoo --no-http \
  < scripts/seed_canonical.py > "$seed_temp"
"$test_python" -m json.tool "$seed_temp" >/dev/null
chmod 600 "$seed_temp"
mv "$seed_temp" .portauth/odoo-agents.json
trap - EXIT
echo "Canonical seed ready: .portauth/odoo-agents.json (owner-only; contains API keys)."
