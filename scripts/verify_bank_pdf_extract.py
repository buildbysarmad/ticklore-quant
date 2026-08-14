"""Verify bank PDF extraction against live PSX annual reports."""

from __future__ import annotations

import tempfile
from pathlib import Path

import httpx

from app.parsers.pdf_pdfplumber import extract_bank_metrics_pdf
from app.services.bank_pdf_pipeline import is_acceptable_bank_extract

JOBS: dict[str, str] = {
    "HBL": "https://dps.psx.com.pk/download/attachment/272195-1.pdf",
    "MCB": "https://dps.psx.com.pk/download/document/272127.pdf",
    "UBL": "https://dps.psx.com.pk/download/document/271999.pdf",
    "BAHL": "https://dps.psx.com.pk/download/document/272165.pdf",
    "NBP": "https://dps.psx.com.pk/download/document/272246.pdf",
    "BOP": "https://dps.psx.com.pk/download/document/272102.pdf",
    "JSBL": "https://dps.psx.com.pk/download/document/272164.pdf",
    "SNBL": "https://dps.psx.com.pk/download/document/270561.pdf",
    "SCBPL": "https://dps.psx.com.pk/download/document/272074.pdf",
}

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ticklore-quant/1.0)"}


def main() -> None:
    passed = 0
    with httpx.Client(follow_redirects=True, timeout=120, headers=HEADERS) as client:
        for sym, url in JOBS.items():
            response = None
            for attempt in range(3):
                try:
                    response = client.get(url)
                    response.raise_for_status()
                    break
                except httpx.HTTPError as exc:
                    if attempt == 2:
                        raise
                    print(f"{sym:6} retry download ({exc})")
            tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
            tmp.write(response.content)
            tmp_path = tmp.name
            tmp.close()

            extract = extract_bank_metrics_pdf(tmp_path, sym, 2025)
            Path(tmp_path).unlink(missing_ok=True)

            if extract is None:
                print(f"{sym:6} FAIL no extract")
                continue

            ok, reason = is_acceptable_bank_extract(extract)
            if ok:
                passed += 1
            status = "PASS" if ok else "FAIL"
            print(
                f"{sym:6} {status:4} | nim={extract.nim} npl={extract.npl_ratio} "
                f"car={extract.car} casa={extract.casa_ratio} cti={extract.cost_to_income}"
            )
            if not ok:
                print(f"       {reason}")

    print(f"--- {passed}/{len(JOBS)} passed quality gate ---")


if __name__ == "__main__":
    main()
