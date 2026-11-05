#!/usr/bin/env bash
set -euo pipefail
cd /home/ubuntu/kyndryl-f26-capstone
source .portauth/keys.env
source .portauth/integration.env
export PORTAUTH_BRENNER_URL=http://127.0.0.1:8070
run_id="uat-offer-$(date -u +%Y%m%dT%H%M%SZ)"
exec .venv/bin/python -m simulation.run --offer-driven --scenario S01 \
  --run-id "$run_id" --port 8765 \
  --public-origin https://demo.16-59-247-54.sslip.io
