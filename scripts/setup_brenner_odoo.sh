#!/usr/bin/env bash
# Start an independent supplier company with the same Odoo image and
# portauth_odoo addon used by the buyer company.
set -euo pipefail
repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repository_root"
trial_python="${PORTAUTH_PYTHON:-.venv/bin/python}"
[[ -x "$trial_python" ]] || trial_python=python3
export PORTAUTH_SHARED_NETWORK="${PORTAUTH_SHARED_NETWORK:-kyndryl-f26-capstone_default}"
trial_project="${BRENNER_ODOO_PROJECT:-kyndryl-brenner-odoo-trial}"
trial_compose=(-p "$trial_project" -f "$repository_root/docker-compose.brenner-odoo.yml")
# Optional cache override for an offline local Docker daemon. Never committed.
if [[ -n "${BRENNER_ODOO_COMPOSE_OVERRIDE:-}" ]]; then
  trial_compose+=(-f "$BRENNER_ODOO_COMPOSE_OVERRIDE")
fi
test -r .portauth/brenner/jwks/buyer_issuer.json || { echo 'Run the integrated stack setup first.' >&2; exit 1; }
docker network inspect "$PORTAUTH_SHARED_NETWORK" >/dev/null
umask 077
"$trial_python" - <<'PY'
import json, secrets
from pathlib import Path
path = Path('.portauth/brenner-odoo-login.json')
data = json.loads(path.read_text()) if path.exists() else {'password': secrets.token_urlsafe(24)}
data.update(url='http://127.0.0.1:8070', database='brenner_company', login='admin')
path.write_text(json.dumps(data, indent=2) + '\n')
path.chmod(0o600)
PY
export BRENNER_TRIAL_PASSWORD
BRENNER_TRIAL_PASSWORD="$("$trial_python" -c "import json; print(json.load(open('.portauth/brenner-odoo-login.json'))['password'])")"
docker image inspect portauth-odoo:local >/dev/null || {
  echo 'Build the shared company image with scripts/setup_environment.sh first.' >&2
  exit 1
}
docker compose "${trial_compose[@]}" up -d --wait --wait-timeout 90 brenner-odoo-db
docker compose "${trial_compose[@]}" stop brenner-odoo >/dev/null
trial_action=--init
if docker compose "${trial_compose[@]}" exec -T brenner-odoo-db psql -U odoo -d brenner_company -tAc \
  "SELECT 1 FROM ir_module_module WHERE name='portauth_odoo' AND state IN ('installed','to upgrade')" 2>/dev/null | grep -qx 1; then
  trial_action=--update
fi
docker compose "${trial_compose[@]}" run --rm --no-deps brenner-odoo \
  odoo --database=brenner_company "$trial_action"=portauth_odoo --without-demo --stop-after-init --no-http
docker compose "${trial_compose[@]}" run --rm --no-deps -e BRENNER_TRIAL_PASSWORD brenner-odoo \
  odoo shell --database=brenner_company --no-http < scripts/configure_brenner_odoo.py
docker compose "${trial_compose[@]}" up -d --wait --wait-timeout 180 brenner-odoo
unset BRENNER_TRIAL_PASSWORD
echo 'Brenner Odoo ready: http://127.0.0.1:8070'
echo 'Login is stored privately in .portauth/brenner-odoo-login.json.'
echo 'To use it: source .portauth/keys.env; source .portauth/integration.env; export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070'
