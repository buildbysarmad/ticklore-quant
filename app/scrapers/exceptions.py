"""Custom exceptions for the pkfinance.info scraper."""


class ScrapingBlockedError(RuntimeError):
    """Legacy exception; trading-hours scrape blocking has been removed."""


class ScrapingAuthError(RuntimeError):
    """Raised when pkfinance.info authentication fails (non-200/302 login response)."""


class ScrapingHTTPError(RuntimeError):
    """Raised on unexpected non-200 HTTP responses during data fetches."""
