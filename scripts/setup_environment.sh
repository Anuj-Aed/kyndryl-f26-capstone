#!/usr/bin/env bash
set -euo pipefail

readonly ODOO_DATABASE="portauth_test"
readonly ODOO_MODULE="portauth_odoo"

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

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

for command_name in docker git curl; do
  command -v "${command_name}" >/dev/null 2>&1 || fail "${command_name} is required."
done
# Run it rather than look it up: Windows' Microsoft Store python3 alias exists
# on PATH but only prints an install hint and exits 49.
"${test_python}" -c '' >/dev/null 2>&1 || fail "Python 3 is required (${test_python}); create .venv or set PORTAUTH_PYTHON."
docker info >/dev/null 2>&1 || fail "Docker is not running or is not accessible."
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required."

wait_for_healthy() {
  local service="$1"
  local attempts="${2:-60}"
  local container_id health
  for ((attempt = 1; attempt <= attempts; attempt++)); do
    container_id="$(docker compose ps -q "${service}")"
    if [[ -n "${container_id}" ]]; then
      health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${container_id}")"
      if [[ "${health}" == "healthy" ]]; then
        return 0
      fi
      if [[ "${health}" == "exited" || "${health}" == "dead" ]]; then
        docker compose logs --tail=80 "${service}" >&2
        fail "${service} stopped before becoming healthy."
      fi
    fi
    sleep 2
  done
  docker compose logs --tail=80 "${service}" >&2
  fail "Timed out waiting for ${service} to become healthy."
}

odoo_stopped=false
restart_odoo_after_failure() {
  local status=$?
  trap - EXIT
  if [[ "${odoo_stopped}" == "true" && "${status}" -ne 0 ]]; then
    echo "Setup failed after stopping Odoo; attempting to restart it..." >&2
    if ! docker compose up -d odoo >/dev/null; then
      echo "WARNING: Odoo could not be restarted; inspect docker compose logs odoo." >&2
    fi
  fi
  exit "${status}"
}
trap restart_odoo_after_failure EXIT

echo "Fetching and verifying the pinned PortAuth source..."
./scripts/fetch_portauth.sh

echo "Building the shared Odoo and pinned PortAuth services..."
docker compose build odoo portauth-issuer portauth-engine

# Create bind sources as the invoking user before Docker can create them as
# root on a clean Linux host. Private setup files remain under a 0700 parent;
# only public JWKS are traversable by the issuer's unprivileged container UID.
(umask 077; mkdir -p .portauth/jwks)
chmod 755 .portauth/jwks

echo "Starting databases, PortAuth, and OPA..."
docker compose up -d odoo-db portauth-db portauth-issuer portauth-engine opa
for service in odoo-db portauth-db portauth-issuer portauth-engine opa; do
  wait_for_healthy "${service}"
done

# Stop only the application process before module maintenance. Named volumes and
# both databases are retained; this script never deletes local data.
docker compose stop odoo >/dev/null 2>&1 || true
odoo_stopped=true

database_exists="$(
  docker compose exec -T odoo-db \
    psql -U odoo -d postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname='${ODOO_DATABASE}'"
)"

module_action="--init"
if [[ "${database_exists}" == "1" ]]; then
  module_table="$(
    docker compose exec -T odoo-db \
      psql -U odoo -d "${ODOO_DATABASE}" -tAc \
      "SELECT to_regclass('public.ir_module_module') IS NOT NULL" \
      2>/dev/null || true
  )"
  if [[ "${module_table}" == "t" ]]; then
    module_state="$(
      docker compose exec -T odoo-db \
        psql -U odoo -d "${ODOO_DATABASE}" -tAc \
        "SELECT COALESCE((SELECT state FROM ir_module_module WHERE name='${ODOO_MODULE}'), '')" \
        2>/dev/null || true
    )"
    if [[ "${module_state}" == "installed" || "${module_state}" == "to upgrade" ]]; then
      module_action="--update"
    fi
  fi
fi

echo "Installing or upgrading ${ODOO_MODULE} in ${ODOO_DATABASE}..."
docker compose run --rm --no-deps odoo \
  odoo --database="${ODOO_DATABASE}" "${module_action}"="${ODOO_MODULE}" \
  --without-demo --stop-after-init --no-http

echo "Starting Odoo..."
docker compose up -d odoo
wait_for_healthy odoo 90
odoo_stopped=false

echo "Registering the issuer and issuing a fresh demo credential..."
./scripts/setup_portauth_demo.sh

trap - EXIT

echo "PASS: full environment is ready (Odoo database: ${ODOO_DATABASE})."
echo "Run ./scripts/smoke_test_environment.sh to verify the complete stack."
