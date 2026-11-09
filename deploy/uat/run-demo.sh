#!/usr/bin/env bash
set -euo pipefail
cd /home/ubuntu/kyndryl-f26-capstone
set -a
source .portauth/keys.env
source .portauth/integration.env
source .portauth/agent-runtime.env
set +a
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070
export PORTAUTH_AGENT_RUNTIME_BIND=0.0.0.0
export PORTAUTH_SUPPLIER_OFFER_DELAY_SECONDS=20
exec .venv/bin/python -m simulation.agent_runtime --port 8765
