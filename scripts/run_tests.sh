#!/usr/bin/env bash
# Run every automated test layer that the environment supports and keep the logs.
#   scripts/run_tests.sh            unit + integration + system + frontend unit
#   scripts/run_tests.sh --e2e      additionally: compose-stack scenarios + Playwright (stack must be running)
# Requires: Python 3.12 venv with backend/requirements-dev.txt, a PostgreSQL superuser DSN in
# DTQ_TEST_ADMIN_DSN (default postgresql://dtq:dtq@127.0.0.1:5432/postgres), Node 22.
set -uo pipefail
cd "$(dirname "$0")/.."
OUT=docs/test-results
mkdir -p "$OUT"
PY=${PYTHON:-python}
status=0
run() { local name=$1; shift; echo "=== $name: $*"; ( "$@" ) 2>&1 | tee "$OUT/$name.log"; local rc=${PIPESTATUS[0]}; echo "=== $name exit $rc"; [ "$rc" -eq 0 ] || status=1; }
run backend-unit-integration-system bash -c "cd backend && $PY -m pytest tests/unit tests/integration tests/system -v -p no:cacheprovider"
run frontend-unit bash -c "cd frontend && npx vitest run"
if [ "${1:-}" = "--e2e" ]; then
  run backend-e2e bash -c "cd backend && DTQ_E2E_API=${DTQ_E2E_API:-http://localhost:8000} $PY -m pytest tests/e2e -v -p no:cacheprovider"
  run frontend-e2e bash -c "cd frontend && npx playwright test"
fi
exit $status
