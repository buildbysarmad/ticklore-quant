"""Reset failed bank PDF jobs and re-run the extraction pipeline."""

from __future__ import annotations

import asyncio

from sqlalchemy import update

from app.core.db import async_session_factory
from app.models.pdf_extraction_job import PdfExtractionJob
from app.services.bank_pdf_pipeline import run_bank_pdf_pipeline


async def main() -> None:
    async with async_session_factory() as db:
        await db.execute(
            update(PdfExtractionJob)
            .where(PdfExtractionJob.status == "failed")
            .values(status="pending", error_message=None)
        )
        await db.commit()

        discovery, extraction = await run_bank_pdf_pipeline(db)
        await db.commit()

        print("discovery:", discovery)
        print("extraction:", extraction)


if __name__ == "__main__":
    asyncio.run(main())
