#!/usr/bin/env bash
# One command from a clean checkout to two independent companies running the
# same Odoo image and PortAuth addon. Development credentials only.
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
"$test_python" -m scripts.prepare_agent_services
# Docker creates missing bind sources as root on Linux. Prepare the supplier's
# public key directory as the caller before starting either of its consumers.
(umask 077; mkdir -p .portauth/brenner/jwks)
chmod 755 .portauth/brenner/jwks
docker compose --profile guard-demo --profile brenner up -d --build --wait --wait-timeout "$wait_timeout" \
  brenner-db brenner-jwks brenner-engine
"$test_python" -m scripts.configure_company_trust --source .portauth/jwks --register
docker compose --profile brenner restart brenner-engine
docker compose --profile brenner up -d --wait --wait-timeout "$wait_timeout" brenner-engine
export PORTAUTH_SHARED_NETWORK="${COMPOSE_PROJECT_NAME:-kyndryl-f26-capstone}_default"
bash scripts/setup_brenner_odoo.sh
PORTAUTH_BRENNER_URL=http://127.0.0.1:8070 \
  "$test_python" -m scripts.integration_env --write .portauth/integration.env
PORTAUTH_AGENT_BRENNER_URL=http://host.docker.internal:8070 \
  docker compose -f deploy/uat/docker-compose.agents.yml up -d --build --wait --wait-timeout "$wait_timeout"
echo "Integrated stack ready. source .portauth/integration.env && source .portauth/agents/client.env, then python -m simulation.run --suite full"
