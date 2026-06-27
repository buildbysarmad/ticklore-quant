#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"

cd "$ROOT_DIR"

if [[ -f .env ]]; then
  export $(grep -v '^#' .env | grep -v '^$' | xargs)
fi

echo "→ Starting PostgreSQL..."
docker compose up -d db

echo "→ Waiting for DB to be healthy..."
until docker inspect --format='{{.State.Health.Status}}' ticklore_quant_db 2>/dev/null | grep -q "healthy"; do
  sleep 1
  echo "  waiting..."
done
echo "✓ DB is healthy"

echo "→ Running Alembic migrations..."
uv run alembic upgrade head

echo "→ Starting FastAPI app..."
uv run uvicorn app.main:app \
  --host "${APP_HOST:-0.0.0.0}" \
  --port "${APP_PORT:-28402}" \
  --reload \
  --log-level "${LOG_LEVEL:-info}"
