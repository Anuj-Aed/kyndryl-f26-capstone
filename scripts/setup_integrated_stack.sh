#!/usr/bin/env bash
# One command from a clean checkout to the combined Odoo + Brenner live stack.
# Reuses the existing setup scripts and adds no services. Development credentials only.
set -euo pipefail
repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${repository_root}"

if [[ -n "${PORTAUTH_PYTHON:-}" ]]; then
  test_python="$PORTAUTH_PYTHON"
elif [[ -x .venv/bin/python ]]; then
  test_python=".venv/bin/python"
elif [[ -x .venv/Scripts/python.exe ]]; then
  test_python=".venv/Scripts/python.exe"  # Windows venv layout
else
  test_python="python3"
fi
wait_timeout=300

# Fail before building anything when another owner's piece is not published yet.
"$test_python" -m scripts.integration_env --check
bash scripts/setup_environment.sh
bash scripts/setup_guard_demo.sh
bash scripts/seed_canonical.sh
# Docker creates missing bind sources as root on Linux. Prepare the supplier's
# public key directory as the caller before starting either of its consumers.
(umask 077; mkdir -p .portauth/brenner/jwks)
chmod 755 .portauth/brenner/jwks
docker compose --profile guard-demo --profile brenner up -d --build --wait --wait-timeout "$wait_timeout" \
  brenner-db brenner-jwks brenner-engine
"$test_python" -m brenner.setup --source .portauth/jwks --register
docker compose --profile brenner restart brenner-engine
docker compose --profile brenner up -d --wait --wait-timeout "$wait_timeout" brenner-engine
docker compose --profile brenner up -d --build --wait --wait-timeout "$wait_timeout" brenner
"$test_python" -m scripts.integration_env --write .portauth/integration.env
echo "Integrated stack ready. source .portauth/keys.env && source .portauth/integration.env, then python -m simulation.run --suite full"
