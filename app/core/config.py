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
    PSX_TRADING_HOURS_START: str = "09:30"
    PSX_TRADING_HOURS_END: str = "15:30"

    # Optional integrations
    TICKLORE_INTEGRATION: bool = False
    OPENDATALOADER_URL: str | None = None

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "console"  # "json" | "console"


settings = Settings()
