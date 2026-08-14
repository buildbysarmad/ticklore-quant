"""Shared Jinja2Templates instance for all route handlers."""
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.core.config import settings
from app.core.formatting import FILTERS

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters.update(FILTERS)
templates.env.globals["ticklore_web_url"] = settings.TICKLORE_WEB_URL
