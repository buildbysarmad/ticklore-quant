.PHONY: start stop restart logs db-shell migrate migrate-down reset-db setup

setup:
	@powershell.exe -ExecutionPolicy Bypass -NoProfile -Command "Get-ChildItem -Recurse -Filter *.ps1 | Unblock-File; Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser -Force; Write-Host 'Done: PS1 scripts unblocked, execution policy set to RemoteSigned for current user.'"

start:
	@powershell.exe -ExecutionPolicy Bypass -NoProfile -File scripts\start.ps1

stop:
	@powershell.exe -ExecutionPolicy Bypass -NoProfile -File scripts\stop.ps1

restart: stop start

logs:
	docker compose logs -f db

db-shell:
	docker exec -it ticklore_quant_db psql -U $${POSTGRES_USER:-tq_user} -d $${POSTGRES_DB:-ticklore_quant}

migrate:
	uv run python -m alembic upgrade head

migrate-down:
	uv run python -m alembic downgrade -1

reset-db:
	docker compose down -v
	docker compose up -d db
	@echo "Waiting for DB..."
	@sleep 5
	uv run python -m alembic upgrade head
	@echo "✓ DB reset complete"
