#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"

cd "$ROOT_DIR"

echo "→ Stopping FastAPI app (if running via PID)..."
if [[ -f .uvicorn.pid ]]; then
  kill "$(cat .uvicorn.pid)" 2>/dev/null && echo "✓ App stopped" || echo "  (already stopped)"
  rm -f .uvicorn.pid
else
  echo "  (no PID file found — stop the terminal running start.sh manually)"
fi

echo "→ Stopping PostgreSQL container..."
docker compose stop db
echo "✓ DB stopped (data volume preserved)"
