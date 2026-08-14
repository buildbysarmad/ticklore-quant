from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # App
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 28402
    ROOT_PATH: str = "/analyzer"

    # Database — required; set via DATABASE_URL env var or .env file
    DATABASE_URL: str

    # pkfinance.info credentials (required for scraping phases)
    PKFINANCE_BASE_URL: str = "https://pkfinance.info"
    PKFINANCE_EMAIL: str = ""
    PKFINANCE_PASSWORD: str = ""

    # Scraper settings
    SCRAPER_RATE_LIMIT_SECONDS: int = 5
    # Skip pkfinance re-scrape in Refresh All when fundamentals are newer than this (days)
    FUNDAMENTALS_REFRESH_DAYS: int = 7
    PSX_TRADING_HOURS_START: str = "09:30"
    PSX_TRADING_HOURS_END: str = "15:30"

    # Optional integrations
    TICKLORE_INTEGRATION: bool = False
    TICKLORE_WEB_URL: str = "http://localhost:28400"
    OPENDATALOADER_URL: str | None = None

    # APScheduler — disabled by default; Ticklore Refresh All owns data ingestion.
    SCHEDULER_ENABLED: bool = False

    # Boot-time company seed, index backfill, and external pipeline (skip-if-fresh).
    STARTUP_BOOTSTRAP_ENABLED: bool = True

    # CORS — comma-separated list of allowed origins (e.g. http://localhost:28400)
    # When TICKLORE_INTEGRATION=true, add ticklore's web origin here
    CORS_ORIGINS: str = ""

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "console"  # "json" | "console"

    # ── Scoring hygiene ────────────────────────────────────────────────────────
    # Universe hygiene: exclude companies with no price in the last N sessions
    ILLIQUID_SESSIONS_THRESHOLD: int = 20

    # Hard disqualifiers (pre-scoring gate)
    # pkfinance stores revenue in millions of PKR (e.g. ENGRO ≈ 406_167 → PKR 406B).
    # Floor ≈ PKR 100M → 100.0 in stored units.
    SCORE_MIN_REVENUE: float = 100.0
    # Net margin plausibility band (as percentage, e.g. 60.0 = 60%)
    SCORE_MAX_NET_MARGIN_PCT: float = 60.0
    SCORE_MIN_NET_MARGIN_PCT: float = -100.0
    # Reject if strictly more than this many core ratios are missing
    SCORE_MAX_MISSING_CORE_RATIOS: int = 3

    # Input sanitization: winsorise ratio inputs at these universe percentiles
    SCORE_WINSOR_LOWER_PCT: float = 1.0
    SCORE_WINSOR_UPPER_PCT: float = 99.0

    # One-off earnings: if |net_profit| > ratio * |revenue|, mark non-operating
    SCORE_ONE_OFF_EARNINGS_RATIO: float = 2.0

    # Data quality: below this score → INSUFFICIENT_RELIABLE_DATA signal
    SCORE_DATA_QUALITY_MIN: float = 60.0

    # ── Swing screener ─────────────────────────────────────────────────────────
    SWING_MIN_AVG_TRADED_VALUE: float = 20_000_000.0  # PKR, 20-day avg (close * volume)
    SWING_MIN_AVG_VOLUME: int = 100_000  # shares, 20-day avg
    SWING_MIN_PRICE: float = 5.0  # PKR floor
    SWING_ATR_PCT_MIN: float = 2.0  # ATR14 / close, percent
    SWING_ATR_PCT_MAX: float = 6.0
    SWING_VOLUME_SPIKE_MULT: float = 1.5  # for breakout lens
    SWING_LOOKBACK_DAYS: int = 20  # consolidation high lookback for breakout lens
    SWING_MIN_ROWS: int = 200  # reuse same floor as technical.py
    SWING_SCREENER_CACHE_TTL_SECONDS: int = 900  # 15 min — live scan is expensive


settings = Settings()
