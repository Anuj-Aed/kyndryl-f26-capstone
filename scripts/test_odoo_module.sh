#!/usr/bin/env bash
# Runs the portauth_odoo Odoo tests against a throwaway copy of portauth_test.
# Exit status is Odoo's: non-zero when any test fails.
set -euo pipefail

readonly SOURCE_DATABASE="portauth_test"
readonly TEST_DATABASE="portauth_test_ci"
readonly ODOO_MODULE="portauth_odoo"

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${repository_root}"

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

for command_name in docker; do
  command -v "${command_name}" >/dev/null 2>&1 || fail "${command_name} is required."
done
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

wait_for_stopped() {
  local service="$1"
  local attempts="${2:-30}"
  for ((attempt = 1; attempt <= attempts; attempt++)); do
    if [[ -z "$(docker compose ps --status running -q "${service}")" ]]; then
      return 0
    fi
    sleep 1
  done
  fail "Timed out waiting for ${service} to stop."
}

# Git Bash on Windows rewrites an argument like /portauth_odoo into a Windows path.
export MSYS_NO_PATHCONV=1

log_file="$(mktemp)"
odoo_stopped=false
filestore_copied=false
# The odoo service is stopped while the tests run, so exec is not available; run a one-off container on the same volume.
run_in_odoo_volume() {
  docker compose run --rm --no-deps --entrypoint sh odoo -c "$1"
}
cleanup() {
  local status=$?
  trap - EXIT
  set +e
  if [[ "${status}" -eq 0 ]]; then
    rm -f "${log_file}"
  else
    echo "Odoo log kept at: ${log_file}" >&2
  fi
  if [[ "${filestore_copied}" == "true" ]]; then
    run_in_odoo_volume "rm -rf /var/lib/odoo/filestore/${TEST_DATABASE}" >/dev/null 2>&1
  fi
  docker compose exec -T odoo-db dropdb -U odoo --if-exists "${TEST_DATABASE}" >/dev/null 2>&1
  if [[ "${odoo_stopped}" == "true" ]]; then
    docker compose up -d odoo >/dev/null 2>&1 \
      && wait_for_healthy odoo 90 \
      || echo "WARNING: Odoo could not be restarted; inspect docker compose logs odoo." >&2
  fi
  exit "${status}"
}
trap cleanup EXIT

docker compose up -d odoo-db >/dev/null
wait_for_healthy odoo-db

# Postgres refuses to copy a database that has other connections open.
odoo_stopped=true
docker compose stop odoo >/dev/null
wait_for_stopped odoo

echo "Copying ${SOURCE_DATABASE} to ${TEST_DATABASE}..."
docker compose exec -T odoo-db dropdb -U odoo --if-exists "${TEST_DATABASE}"
docker compose exec -T odoo-db createdb -U odoo -T "${SOURCE_DATABASE}" "${TEST_DATABASE}"
# createdb copies the database but not Odoo's filestore; without it Odoo fails to read attachments and regenerates assets.
filestore_copied=true
run_in_odoo_volume "rm -rf /var/lib/odoo/filestore/${TEST_DATABASE} && cp -a /var/lib/odoo/filestore/${SOURCE_DATABASE} /var/lib/odoo/filestore/${TEST_DATABASE}"

echo "Running ${ODOO_MODULE} tests..."
set +e
docker compose run --rm --no-deps odoo \
  odoo --database="${TEST_DATABASE}" --update="${ODOO_MODULE}" \
  --test-enable --test-tags="/${ODOO_MODULE}" --stop-after-init 2>&1 | tee "${log_file}"
odoo_status="${PIPESTATUS[0]}"
set -e

echo
summary="$(grep -E "odoo\.tests\.result" "${log_file}" | tail -n 1 || true)"
echo "${summary}"
if [[ "${odoo_status}" -eq 0 && ( -z "${summary}" || "${summary}" == *" of 0 tests "* ) ]]; then
  echo "ERROR: Odoo ran no tests; check the --test-tags selector." >&2
  odoo_status=1
fi
exit "${odoo_status}"
