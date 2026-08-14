from fastapi import APIRouter

from app.api import (
    changes,
    companies,
    health,
    insights,
    pages,
    partials,
    pipeline,
    screener,
    scores,
    swing_screener,
    watchlist,
)

router = APIRouter(prefix="/analyzer")
# API routers before pages so content-negotiated paths (screener, watchlist)
# are not shadowed by bare HTML page handlers.
router.include_router(health.router)
router.include_router(companies.router)
router.include_router(screener.router)
router.include_router(scores.router)
router.include_router(swing_screener.router)
router.include_router(changes.router)
router.include_router(watchlist.router)
router.include_router(insights.router)
router.include_router(pipeline.router)
router.include_router(partials.router)
router.include_router(pages.router)
