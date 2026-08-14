"""Bank annual-report PDF discovery, extraction queue, and batch processing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.bank_metric import BankMetric
from app.models.company import Company, actively_listed
from app.models.pdf_extraction_job import PdfExtractionJob
from app.parsers.pdf_pdfplumber import BankMetricExtract
from app.scrapers.psx_pdf import discover_bank_pdfs
from app.services.ingest import ingest_bank_pdf

_log = structlog.get_logger(__name__)

# PDF-sourced metrics required for meaningful bank scoring.
_PDF_CORE_METRICS: tuple[str, ...] = ("nim", "npl_ratio", "car", "casa_ratio")
_SUPPORTING_METRICS: tuple[str, ...] = ("cost_to_income", "nii", "advances", "deposits")
_MIN_CORE_METRICS = 3
_MIN_CORE_WITH_SUPPORT = 2
_MIN_SUPPORTING_METRICS = 2
_MAX_FISCAL_AGE_YEARS = 6


@dataclass(frozen=True)
class DiscoverBankPdfsResult:
    banks_checked: int
    queued: int
    already_done: int
    no_listings: int
    errors: int


@dataclass(frozen=True)
class ProcessBankPdfsResult:
    processed: int
    succeeded: int
    failed: int
    skipped: int


def is_acceptable_bank_extract(
    extract: BankMetricExtract,
    *,
    min_core_fields: int = _MIN_CORE_METRICS,
) -> tuple[bool, str]:
    """Return (ok, reason) — only persist extracts with enough plausible core metrics."""
    from app.analysis.fundamental_bank import _bank_metrics_implausible

    present = sum(
        1 for attr in _PDF_CORE_METRICS if getattr(extract, attr, None) is not None
    )
    supporting = sum(
        1 for attr in _SUPPORTING_METRICS if getattr(extract, attr, None) is not None
    )
    if present < min_core_fields and not (
        present >= _MIN_CORE_WITH_SUPPORT and supporting >= _MIN_SUPPORTING_METRICS
    ):
        return False, f"only {present}/{len(_PDF_CORE_METRICS)} core bank metrics extracted"

    class _Probe:
        fiscal_year = extract.fiscal_year
        nim = extract.nim
        npl_ratio = extract.npl_ratio
        car = extract.car
        casa_ratio = extract.casa_ratio

    if _bank_metrics_implausible(_Probe()):
        return False, "extracted metrics outside plausible PSX bands"

    return True, ""


async def discover_and_queue_bank_pdfs(
    db: AsyncSession,
    *,
    max_years_per_bank: int = 2,
) -> DiscoverBankPdfsResult:
    """Discover PSX annual-report PDFs for active banks and queue extraction jobs.

    Only queues fiscal years that:
    - are within the last ``_MAX_FISCAL_AGE_YEARS`` calendar years
    - do not already have a row in ``bank_metrics``
    - do not already have a completed extraction job
    """
    log = _log.bind(fn="discover_and_queue_bank_pdfs")
    current_year = datetime.now(UTC).year
    min_fy = current_year - _MAX_FISCAL_AGE_YEARS

    bank_result = await db.execute(
        select(Company).where(actively_listed(), Company.is_bank.is_(True)).order_by(Company.symbol)
    )
    banks = bank_result.scalars().all()

    if not banks:
        log.warning("bank_pdf.discover.no_banks")
        return DiscoverBankPdfsResult(0, 0, 0, 0, 0)

    bank_ids = [b.id for b in banks]
    bm_result = await db.execute(
        select(BankMetric.company_id, BankMetric.fiscal_year).where(
            BankMetric.company_id.in_(bank_ids)
        )
    )
    metrics_by_company: dict[int, set[int]] = {}
    for company_id, fy in bm_result.all():
        metrics_by_company.setdefault(company_id, set()).add(fy)

    job_result = await db.execute(
        select(PdfExtractionJob).where(PdfExtractionJob.company_id.in_(bank_ids))
    )
    jobs_by_key: dict[tuple[int, int], PdfExtractionJob] = {
        (j.company_id, j.fiscal_year): j for j in job_result.scalars().all()
    }

    queued = 0
    already_done = 0
    no_listings = 0
    errors = 0

    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0)) as client:
        for bank in banks:
            existing_fys = metrics_by_company.get(bank.id, set())
            try:
                listings = await discover_bank_pdfs(bank.symbol, client=client)
            except Exception as exc:
                errors += 1
                log.warning(
                    "bank_pdf.discover.symbol_failed",
                    symbol=bank.symbol,
                    error=str(exc),
                )
                await asyncio.sleep(settings.SCRAPER_RATE_LIMIT_SECONDS)
                continue

            if not listings:
                no_listings += 1
                log.info("bank_pdf.discover.no_listings", symbol=bank.symbol)
                await asyncio.sleep(settings.SCRAPER_RATE_LIMIT_SECONDS)
                continue

            candidates = [
                listing
                for listing in listings
                if listing.fiscal_year >= min_fy and listing.fiscal_year not in existing_fys
            ][:max_years_per_bank]

            for listing in candidates:
                key = (bank.id, listing.fiscal_year)
                existing_job = jobs_by_key.get(key)

                if existing_job is not None and existing_job.status == "done":
                    already_done += 1
                    continue

                if (
                    existing_job is not None
                    and existing_job.status == "failed"
                    and (existing_job.attempts or 0) >= 5
                ):
                    already_done += 1
                    continue

                if existing_job is None:
                    job = PdfExtractionJob(
                        company_id=bank.id,
                        fiscal_year=listing.fiscal_year,
                        pdf_url=listing.pdf_url,
                        status="pending",
                        attempts=0,
                    )
                    db.add(job)
                    await db.flush()
                    jobs_by_key[key] = job
                else:
                    existing_job.pdf_url = listing.pdf_url
                    if existing_job.status in ("failed", "ocr_fallback"):
                        existing_job.status = "pending"
                    await db.flush()

                queued += 1
                log.info(
                    "bank_pdf.discover.queued",
                    symbol=bank.symbol,
                    fiscal_year=listing.fiscal_year,
                    pdf_url=listing.pdf_url,
                )

            await asyncio.sleep(settings.SCRAPER_RATE_LIMIT_SECONDS)

    log.info(
        "bank_pdf.discover.complete",
        banks_checked=len(banks),
        queued=queued,
        already_done=already_done,
        no_listings=no_listings,
        errors=errors,
    )
    return DiscoverBankPdfsResult(
        banks_checked=len(banks),
        queued=queued,
        already_done=already_done,
        no_listings=no_listings,
        errors=errors,
    )


async def process_pending_bank_pdf_jobs(
    db: AsyncSession,
    *,
    limit: int = 20,
) -> ProcessBankPdfsResult:
    """Process pending PDF extraction jobs (newest fiscal years first)."""
    log = _log.bind(fn="process_pending_bank_pdf_jobs")

    result = await db.execute(
        select(PdfExtractionJob, Company.symbol)
        .join(Company, Company.id == PdfExtractionJob.company_id)
        .where(
            PdfExtractionJob.status == "pending",
            actively_listed(),
            Company.is_bank.is_(True),
        )
        .order_by(PdfExtractionJob.fiscal_year.desc(), Company.symbol)
        .limit(limit)
    )
    rows = result.all()

    if not rows:
        log.info("bank_pdf.process.no_pending")
        return ProcessBankPdfsResult(0, 0, 0, 0)

    processed = 0
    succeeded = 0
    failed = 0
    skipped = 0

    for job, symbol in rows:
        processed += 1
        try:
            before_status = job.status
            await ingest_bank_pdf(
                symbol,
                job.fiscal_year,
                db,
                pdf_url=job.pdf_url,
            )
            await db.refresh(job)
            if job.status == "done":
                succeeded += 1
            elif before_status == job.status and job.status == "pending":
                skipped += 1
            else:
                failed += 1
        except Exception as exc:
            failed += 1
            log.error(
                "bank_pdf.process.job_failed",
                symbol=symbol,
                fiscal_year=job.fiscal_year,
                error=str(exc),
            )

        await asyncio.sleep(1)

    log.info(
        "bank_pdf.process.complete",
        processed=processed,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
    )
    return ProcessBankPdfsResult(
        processed=processed,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
    )


async def run_bank_pdf_pipeline(
    db: AsyncSession,
    *,
    max_years_per_bank: int = 2,
    extraction_batch_size: int = 20,
) -> tuple[DiscoverBankPdfsResult, ProcessBankPdfsResult]:
    """Discover + extract in one call (used by scheduler and external refresh)."""
    discovery = await discover_and_queue_bank_pdfs(db, max_years_per_bank=max_years_per_bank)
    extraction = await process_pending_bank_pdf_jobs(db, limit=extraction_batch_size)
    return discovery, extraction
