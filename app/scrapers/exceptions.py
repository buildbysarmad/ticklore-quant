"""Custom exceptions for the pkfinance.info scraper."""


class ScrapingBlockedError(RuntimeError):
    """Raised when scraping is attempted during PSX trading hours (09:30–15:30 PKT)."""


class ScrapingAuthError(RuntimeError):
    """Raised when pkfinance.info authentication fails (non-200/302 login response)."""


class ScrapingHTTPError(RuntimeError):
    """Raised on unexpected non-200 HTTP responses during data fetches."""
