#!/usr/bin/env bash
# All offline/native tests and live acceptance against the existing local stack.
set -euo pipefail
suite_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$suite_root"
umask 077
suite_python="${PORTAUTH_PYTHON:-}"
if [[ -z "$suite_python" ]]; then
  if [[ -x .venv/bin/python ]]; then suite_python="$PWD/.venv/bin/python"
  elif [[ -x .venv/Scripts/python.exe ]]; then suite_python="$PWD/.venv/Scripts/python.exe"
  else suite_python=python3
  fi
fi
for suite_config in .portauth/keys.env .portauth/integration.env; do
  [[ -f "$suite_config" ]] || { echo "Missing $suite_config; run scripts/setup_integrated_stack.sh first." >&2; exit 2; }
  source "$suite_config"
done
export PORTAUTH_BRENNER_URL="${PORTAUTH_TEST_BRENNER_URL:-http://127.0.0.1:8070}"
export PORTAUTH_PYTHON="$suite_python"
exec "$suite_python" -m scripts.run_all_tests "$@"
