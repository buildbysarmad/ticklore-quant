.PHONY: start stop restart logs db-shell migrate migrate-down reset-db

start:
	@bash scripts/start.sh

stop:
	@bash scripts/stop.sh

restart: stop start

logs:
	docker compose logs -f db

db-shell:
	docker exec -it ticklore_quant_db psql -U $${POSTGRES_USER:-tq_user} -d $${POSTGRES_DB:-ticklore_quant}

migrate:
	uv run alembic upgrade head

migrate-down:
	uv run alembic downgrade -1

reset-db:
	docker compose down -v
	docker compose up -d db
	@echo "Waiting for DB..."
	@sleep 5
	uv run alembic upgrade head
	@echo "✓ DB reset complete"
