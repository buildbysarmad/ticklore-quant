# Phase 1 — Project Scaffold

## Goal
Working repo skeleton with all config, logging, and DB connectivity in place.
No business logic yet. End state: `uvicorn app.main:app` starts without errors.

## Deliverables

### `pyproject.toml`
Full project metadata with:
- `[tool.pytest.ini_options]` — asyncio_mode = "auto", testpaths
- `[tool.ruff]` — line-length 100, select = ["E","F","I","UP","N"]
- `[tool.mypy]` — strict = true

### `requirements.txt` (pinned)
```
fastapi>=0.115
uvicorn[standard]>=0.30
sqlalchemy[asyncio]>=2.0
asyncpg>=0.29
alembic>=1.13
pydantic>=2.7
pydantic-settings>=2.3
structlog>=24.2
httpx>=0.27
psxdata>=0.3
pandas>=2.2
pandas-ta>=0.3.14b
numpy>=1.26
quantstats>=0.0.62
plotly>=5.22
pdfplumber>=0.11
jinja2>=3.1
python-multipart>=0.0.9
apscheduler>=3.10
```

### `app/core/config.py`
pydantic-settings BaseSettings with:
- `DATABASE_URL` (asyncpg DSN)
- `PKFINANCE_EMAIL`, `PKFINANCE_PASSWORD` (scraper creds)
- `OPENDATALOADER_URL` (OCR satellite, optional)
- `TICKLORE_INTEGRATION` (bool, default False)
- `PSX_TRADING_HOURS_START`, `PSX_TRADING_HOURS_END` (default "09:30", "15:30")
- `SCRAPER_RATE_LIMIT_SECONDS` (default 5)
- `APP_HOST`, `APP_PORT` (default "0.0.0.0", 28402)
- `ROOT_PATH` (default "/analyzer" for Nginx prefix-awareness)
- `LOG_LEVEL` (default "INFO")

### `app/core/logging.py`
structlog configuration:
- JSON renderer in production, ConsoleRenderer in development
- Context vars: `request_id`, `symbol`, `phase`
- Bound logger factory exported as `get_logger`

### `app/core/db.py`
- `AsyncEngine` via `create_async_engine`
- `AsyncSessionLocal` sessionmaker
- `get_db` FastAPI dependency (yields session, commits on success, rolls back on exception)
- `Base` re-exported from `app/models/base.py`

### `app/main.py`
- FastAPI app with `root_path=settings.ROOT_PATH`
- Lifespan context manager (startup: log config + test DB connection; shutdown: dispose engine)
- Include router from `app/api/router.py`
- Static files mount at `/analyzer/static`
- Jinja2 templates setup

### `app/api/health.py`
```
GET /analyzer/health
→ {"status": "ok", "db": "connected", "version": "0.1.0"}
```

### `.env.example`
All settings with placeholder values and comments.

### `.gitignore`
Python standard + `.env`, `__pycache__`, `.pytest_cache`, `alembic/versions/*.pyc`

## Tests
- `tests/integration/test_health.py` — HTTP GET /analyzer/health returns 200

## Definition of Done
- `uvicorn app.main:app --port 28402` starts cleanly
- `/analyzer/health` returns 200
- structlog outputs structured JSON
- All mypy/ruff checks pass
