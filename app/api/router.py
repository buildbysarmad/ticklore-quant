from fastapi import APIRouter

from app.api import health

router = APIRouter(prefix="/analyzer")
router.include_router(health.router)
