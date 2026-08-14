"""JSON API endpoints for Insights analysis."""

import structlog
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.schemas.insights import (
    AssetAllocationResponse,
    CagrRankingRow,
    CagrResponse,
    ParetoResponse,
    ValuationResponse,
)
from app.services import insights_service

router = APIRouter(prefix="/insights", tags=["insights"])
_log = structlog.get_logger(__name__)


@router.get("/cagr/{symbol}", response_model=CagrResponse | None)
async def cagr_detail(
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> CagrResponse | None:
    return await insights_service.get_cagr_data(symbol.upper(), db)


@router.get("/cagr-rankings", response_model=list[CagrRankingRow])
async def cagr_rankings(
    db: AsyncSession = Depends(get_session),
) -> list[CagrRankingRow]:
    return await insights_service.get_all_cagr_rankings(db)


@router.get("/pareto", response_model=ParetoResponse)
async def pareto(
    type: str = Query(default="returns", pattern="^(returns|volume)$"),
    db: AsyncSession = Depends(get_session),
) -> ParetoResponse:
    return await insights_service.get_pareto_data(db, analysis_type=type)


@router.get("/asset-allocation", response_model=AssetAllocationResponse)
async def asset_allocation(
    age: int = Query(ge=1, le=120),
    db: AsyncSession = Depends(get_session),
) -> AssetAllocationResponse:
    return await insights_service.get_asset_allocation(age, db)


@router.get("/valuation/{symbol}", response_model=ValuationResponse | None)
async def valuation(
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> ValuationResponse | None:
    return await insights_service.get_valuation_data(symbol.upper(), db)
