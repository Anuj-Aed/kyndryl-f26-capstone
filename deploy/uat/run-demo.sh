#!/usr/bin/env bash
set -euo pipefail
cd /home/ubuntu/kyndryl-f26-capstone
set -a
source .portauth/integration.env
source .portauth/agent-runtime.env
test -f .portauth/agents/client.env
docker compose -f deploy/uat/docker-compose.agents.yml up -d --build --wait --wait-timeout 300
source .portauth/agents/client.env
set +a
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070
export PORTAUTH_AGENT_RUNTIME_BIND=0.0.0.0
export PORTAUTH_SUPPLIER_OFFER_DELAY_SECONDS=20
exec .venv/bin/python -m simulation.agent_runtime --port 8765
