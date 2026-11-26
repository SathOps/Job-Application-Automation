#!/usr/bin/env bash
# Start the dashboard: http://localhost:8000
#   ./run.sh          your real tracker (data/tracker.db)
#   ./run.sh --demo   made-up demo data (data/demo.db), to preview the dashboard
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8000}"

# Already running (e.g. started automatically at login)? Just open the dashboard.
if curl -fsS -m 2 "http://127.0.0.1:${PORT}/api/assist/ping" >/dev/null 2>&1; then
  echo "The app is already running: opening http://localhost:${PORT}"
  [[ -z "${JOBAPP_NO_BROWSER:-}" ]] && open "http://localhost:${PORT}"
  exit 0
fi

if [[ ! -d frontend/node_modules ]]; then
  echo "Installing dashboard dependencies…"
  (cd frontend && npm install --no-audit --no-fund)
fi
if [[ ! -f frontend/dist/index.html ]] || [[ -n "$(find frontend/src frontend/index.html -newer frontend/dist/index.html 2>/dev/null | head -1)" ]]; then
  echo "Building the dashboard…"
  (cd frontend && npm run build >/dev/null)
fi

cd backend
uv sync --python 3.12 -q

if [[ "${1:-}" == "--demo" ]]; then
  export JOBAPP_DB=../data/demo.db
  [[ -f ../data/demo.db ]] || uv run python -m app.seed_demo
  echo "Demo mode: showing made-up data from data/demo.db"
fi

[[ -z "${JOBAPP_NO_BROWSER:-}" ]] && ( sleep 1.5 && open "http://localhost:${PORT}" ) >/dev/null 2>&1 &
echo "Dashboard running at http://localhost:${PORT}  (Ctrl+C to stop)"
# caffeinate keeps the Mac from falling asleep while the app runs (the screen can still turn off), so job search,
# inbox checks and overnight filling keep going at night. -s only applies on the charger.
exec caffeinate -is uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port "$PORT"
