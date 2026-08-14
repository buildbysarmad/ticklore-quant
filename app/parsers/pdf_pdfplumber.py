"""Primary PDF parser for bank annual reports using pdfplumber.

Extracts key bank metrics from SBP BPRD-style tables and from the multi-year
"Growth at a Glance" / ratio summary sections common in PSX bank annual reports.
Returns None when too few metrics are found so the caller can trigger OCR fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import pdfplumber
import structlog

_log = structlog.get_logger(__name__)

# ── Metric name → aliases (longer / more specific aliases win on tie) ────────
_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "nim": (
        "net interest margin",
        "nim",
        "net interest margin %",
        "net interest margin(%)",
    ),
    "npl_ratio": (
        "infection ratio - npls/ gross advances",
        "npls/ gross advances",
        "npls to gross advances ratio",
        "npls to gross advances",
        "npl to gross advances",
        "non-performing loans ratio",
        "npl ratio",
        "npl %",
        "npls ratio",
        "non performing loans ratio",
        "non-performing loans to total advances",
    ),
    "car": (
        "total capital adequacy ratio",
        "capital adequacy ratio",
        "total capital to rwa",
        "total eligible capital to rwa",
        "car",
        "capital adequacy ratio %",
        "capital adequacy ratio(%)",
    ),
    "casa_ratio": (
        "casa to total deposits",
        "casa ratio",
        "current and savings account ratio",
        "casa %",
        "casa deposits %",
        "casa",
    ),
    "cost_to_income": (
        "cost to income ratio",
        "cost-to-income ratio",
        "cost : income ratio",
        "cost to income",
        "cost / income ratio",
        "administrative expenses to net income",
    ),
    "nii": (
        "net interest income",
        "nii",
        "net mark-up / interest income",
        "net markup income",
    ),
    "advances": (
        "total advances",
        "gross advances",
        "net advances",
        "loans and advances",
        "advances",
    ),
    "deposits": (
        "total deposits",
        "customer deposits",
        "deposits",
    ),
}

_MAX_TABLE_PAGES: int = 25
_MAX_TEXT_PAGES: int = 200
_MIN_METRICS: int = 3

_TEXT_PAGE_KEYWORDS: tuple[str, ...] = (
    "growth at a glance",
    "key performance",
    "performance ratios",
    "6 years",
    "asset quality",
    "risk adequacy",
    "capital adequacy",
    "net interest margin",
    "cost to income",
    "cost : income",
    "casa",
    "npl",
    "profitability ratios",
)

_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_NUM_TOKEN_RE = re.compile(r"([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*%?")

_NARRATIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"capital adequacy ratio[^0-9]{0,40}(\d+(?:\.\d+)?)\s*%", re.I), "car"),
    (re.compile(r"\bnpl ratio[^0-9]{0,40}(\d+(?:\.\d+)?)\s*%", re.I), "npl_ratio"),
    (
        re.compile(r"cost[\s:\-]+income ratio[^0-9]{0,40}(\d+(?:\.\d+)?)\s*%", re.I),
        "cost_to_income",
    ),
    (re.compile(r"net interest margin[^0-9]{0,40}(\d+(?:\.\d+)?)\s*%", re.I), "nim"),
    (
        re.compile(
            r"casa\s+(?:ratio|to\s+total\s+deposits)[^0-9]{0,40}(\d+(?:\.\d+)?)\s*%",
            re.I,
        ),
        "casa_ratio",
    ),
)

_RATIO_METRICS = frozenset({"nim", "npl_ratio", "car", "casa_ratio", "cost_to_income"})
_AMOUNT_METRICS = frozenset({"nii", "advances", "deposits"})
_MIN_AMOUNT_VALUE = Decimal("100000")


def _alias_in_header(alias: str, header: str) -> bool:
    """Match alias in header; short aliases require word boundaries."""
    if len(alias) <= 3:  # noqa: PLR2004
        return re.search(rf"\b{re.escape(alias)}\b", header) is not None
    return alias in header


def _line_confidence(label: str, metric: str, value: Decimal, line: str) -> int:
    """Higher score = more trustworthy extraction for this metric."""
    lowered = label.lower()
    score = 0
    if "%" in line:
        score += 10

    matched_aliases = [a for a in _METRIC_ALIASES[metric] if _alias_in_header(a, lowered)]
    if matched_aliases:
        score += len(max(matched_aliases, key=len))

    if metric == "nim" and "margin" not in lowered:
        score -= 20
    if metric == "car" and "capital" not in lowered and "rwa" not in lowered:
        score -= 20
    if metric == "npl_ratio" and "npl" not in lowered:
        score -= 20
    if metric == "casa_ratio" and "casa" not in lowered:
        score -= 20

    if metric in _RATIO_METRICS and Decimal("0") < value <= Decimal("100"):
        score += 5
    if metric in _AMOUNT_METRICS and value >= _MIN_AMOUNT_VALUE:
        score += 10
    if metric in ("advances", "deposits") and "total" in lowered:
        score += 8

    return score


@dataclass(frozen=True)
class BankMetricExtract:
    """Extracted bank metrics from an annual report PDF."""

    symbol: str
    fiscal_year: int
    nim: Decimal | None
    npl_ratio: Decimal | None
    car: Decimal | None
    casa_ratio: Decimal | None
    cost_to_income: Decimal | None
    nii: Decimal | None
    advances: Decimal | None
    deposits: Decimal | None
    source: str = "pdf_pdfplumber"


def _clean_number(text: str) -> Decimal | None:
    """Strip formatting characters and return a Decimal, or None on failure."""
    cleaned = re.sub(r"[%,\s\(\)\*]", "", text.strip())
    if not cleaned or cleaned in ("-", "—", "n/a", "nil"):
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _normalize_label(label: str) -> str:
    """Strip leading row numbers and trailing unit markers from table labels."""
    cleaned = re.sub(r"^\d+\s+", "", label.strip())
    cleaned = cleaned.rstrip(' %"').strip()
    cleaned = re.sub(r"[^\w\s\-:()/]", " ", cleaned)
    return " ".join(cleaned.split())


def _match_metric(header: str) -> str | None:
    """Return the metric key if *header* matches any known alias, else None."""
    h = _normalize_label(header).lower()
    if not h:
        return None

    if h == "casa":
        return "casa_ratio"

    # NPL lines often mention "advances" — prefer the NPL interpretation.
    if "npl" in h and "advance" in h:
        for alias in _METRIC_ALIASES["npl_ratio"]:
            if alias in h:
                return "npl_ratio"

    best_len = 0
    best_metric: str | None = None
    for metric, aliases in _METRIC_ALIASES.items():
        for alias in aliases:
            if _alias_in_header(alias, h) and len(alias) > best_len:
                best_len = len(alias)
                best_metric = metric
    return best_metric


def _numeric_tokens(line: str) -> list[Decimal]:
    values: list[Decimal] = []
    for match in _NUM_TOKEN_RE.finditer(line):
        value = _clean_number(match.group(1))
        if value is not None:
            values.append(value)
    return values


def _year_column_index(lines: list[str], fiscal_year: int) -> int | None:
    """Return the 0-based column index for *fiscal_year* in a multi-year header."""
    for line in lines:
        years = [int(match.group(1)) for match in _YEAR_RE.finditer(line)]
        if len(years) >= 3 and fiscal_year in years:  # noqa: PLR2004
            return years.index(fiscal_year)
    return None


def _pick_column_value(values: list[Decimal], column_index: int | None) -> Decimal | None:
    if not values:
        return None
    # Compact YoY blocks (2–3 columns) almost always put the latest year last.
    if len(values) <= 3:  # noqa: PLR2004
        return values[-1]
    if column_index is not None and column_index < len(values):
        return values[column_index]
    return values[-1]


def _strip_leading_row_number(line: str) -> str:
    return re.sub(r"^\d+\s+", "", line.strip())


def _metric_segment_starts(line: str) -> list[int]:
    """Return start indices of embedded metric headers within one PDF text line."""
    starts: set[int] = {0}
    for match in re.finditer(r"[\d,.]+(?:%)?\s+", line):
        pos = match.end()
        if pos >= len(line):
            continue
        if _match_metric(line[pos : pos + 80]):
            starts.add(pos)
    return sorted(starts)


def _parse_metric_segment(
    segment: str,
    full_line: str,
    *,
    fiscal_year: int,
    column_index: int | None,
) -> list[tuple[str, Decimal, int]]:
    """Parse one metric/value segment from a (possibly combined) PDF text line."""
    results: list[tuple[str, Decimal, int]] = []
    stripped = segment.strip()
    if not stripped:
        return results

    first_num = _NUM_TOKEN_RE.search(stripped)
    value_tail = stripped[first_num.start() :] if first_num is not None else ""
    multi_year_row = first_num is not None and (
        stripped.count("%") >= 3  # noqa: PLR2004
        or len(_numeric_tokens(value_tail)) >= 2
    )

    if not multi_year_row:
        for pattern, metric in _NARRATIVE_PATTERNS:
            match = pattern.search(stripped)
            if match is not None:
                value = _clean_number(match.group(1))
                if value is not None:
                    results.append(
                        (metric, value, _line_confidence(stripped, metric, value, stripped) + 15)
                    )

    if first_num is None:
        return results

    label = stripped[: first_num.start()]
    metric = _match_metric(label)
    if metric is None:
        return results

    normalized_label = _normalize_label(label).lower()
    if metric == "casa_ratio":
        tokens = normalized_label.split()
        structured_casa = tokens and tokens[0] == "casa" and (
            len(tokens) == 1 or tokens[1] in ("to", "ratio", "%")
        )
        if (
            not structured_casa
            and "casa to total" not in normalized_label
            and "casa ratio" not in normalized_label
        ):
            return results
    if metric in _RATIO_METRICS and len(normalized_label) > 60:  # noqa: PLR2004
        return results

    values = _numeric_tokens(stripped[first_num.start() :])
    if not values:
        return results

    value = _pick_column_value(values, column_index)
    if value is None:
        return results

    if metric in _RATIO_METRICS:
        if "%" not in stripped and value > 100:  # noqa: PLR2004
            return results
        results.append((metric, value, _line_confidence(label, metric, value, full_line)))
        return results

    if metric in _AMOUNT_METRICS and value >= _MIN_AMOUNT_VALUE:
        results.append((metric, value, _line_confidence(label, metric, value, full_line)))
    return results


def _extract_from_text_line(
    line: str,
    *,
    fiscal_year: int,
    column_index: int | None,
) -> list[tuple[str, Decimal, int]]:
    """Return (metric, value, confidence) tuples parsed from one text line."""
    stripped = _strip_leading_row_number(line)
    if not stripped:
        return []

    starts = _metric_segment_starts(stripped)
    results: list[tuple[str, Decimal, int]] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(stripped)
        segment = stripped[start:end]
        results.extend(
            _parse_metric_segment(
                segment,
                stripped,
                fiscal_year=fiscal_year,
                column_index=column_index,
            )
        )
    return results


def _extract_from_text(
    page_texts: list[str],
    fiscal_year: int,
) -> dict[str, Decimal | None]:
    """Parse multi-year ratio rows and narrative mentions from page text."""
    lines: list[str] = []
    for text in page_texts:
        lines.extend(text.splitlines())

    column_index = _year_column_index(lines, fiscal_year)
    merged: dict[str, Decimal | None] = {}
    confidence: dict[str, int] = {}

    for line in lines:
        for metric, value, score in _extract_from_text_line(
            line,
            fiscal_year=fiscal_year,
            column_index=column_index,
        ):
            prev = confidence.get(metric, -1)
            if score > prev:
                merged[metric] = value
                confidence[metric] = score

    return merged


def _page_is_relevant(text: str) -> bool:
    lowered = text.lower()
    if any(keyword in lowered for keyword in _TEXT_PAGE_KEYWORDS):
        return True
    for line in text.splitlines():
        years = [int(match.group(1)) for match in _YEAR_RE.finditer(line)]
        if len(years) >= 4:  # noqa: PLR2004
            return True
    return False


def _extract_from_table(
    rows: list[list[str | None]],
    symbol: str,
    fiscal_year: int,
) -> dict[str, Decimal | None] | None:
    """Scan a table for metric rows and return a partial metric dict."""
    del symbol, fiscal_year  # kept for API symmetry with callers/tests
    found: dict[str, Decimal | None] = {}

    for row in rows:
        if not row:
            continue
        header_cell = row[0] if row[0] is not None else ""
        metric = _match_metric(str(header_cell))
        if metric is None:
            continue

        value: Decimal | None = None
        for cell in reversed(row[1:]):
            if cell is not None and str(cell).strip():
                value = _clean_number(str(cell))
                if value is not None:
                    break

        found[metric] = value

    if len(found) < _MIN_METRICS:
        return None

    return found


def extract_bank_metrics_pdf(
    pdf_path: str,
    symbol: str,
    fiscal_year: int,
) -> BankMetricExtract | None:
    """Extract bank metrics from an annual report PDF using pdfplumber."""
    log = _log.bind(symbol=symbol, fiscal_year=fiscal_year, pdf_path=pdf_path)
    log.info("pdf_pdfplumber.extract.start")

    merged: dict[str, Decimal | None] = {}

    try:
        with pdfplumber.open(pdf_path) as pdf:
            table_pages = pdf.pages[:_MAX_TABLE_PAGES]
            for page_num, page in enumerate(table_pages, start=1):
                for table in page.extract_tables() or []:
                    if not table:
                        continue
                    result = _extract_from_table(table, symbol, fiscal_year)
                    if result is not None:
                        merged.update(result)
                        log.debug(
                            "pdf_pdfplumber.extract.table_match",
                            page=page_num,
                            metrics_found=list(result.keys()),
                        )

            relevant_texts: list[str] = []
            for page in pdf.pages[:_MAX_TEXT_PAGES]:
                text = page.extract_text() or ""
                if _page_is_relevant(text):
                    relevant_texts.append(text)

            if relevant_texts:
                text_result = _extract_from_text(relevant_texts, fiscal_year)
                merged.update({k: v for k, v in text_result.items() if v is not None})
                if text_result:
                    log.debug(
                        "pdf_pdfplumber.extract.text_match",
                        metrics_found=sorted(text_result.keys()),
                    )

    except FileNotFoundError:
        log.error("pdf_pdfplumber.extract.file_not_found")
        return None
    except Exception as exc:
        log.error("pdf_pdfplumber.extract.error", error=str(exc))
        return None

    if len(merged) < _MIN_METRICS:
        log.info(
            "pdf_pdfplumber.extract.insufficient_metrics",
            metrics_found=len(merged),
            keys=sorted(merged.keys()),
        )
        return None

    extract = BankMetricExtract(
        symbol=symbol,
        fiscal_year=fiscal_year,
        nim=merged.get("nim"),
        npl_ratio=merged.get("npl_ratio"),
        car=merged.get("car"),
        casa_ratio=merged.get("casa_ratio"),
        cost_to_income=merged.get("cost_to_income"),
        nii=merged.get("nii"),
        advances=merged.get("advances"),
        deposits=merged.get("deposits"),
        source="pdf_pdfplumber",
    )

    log.info(
        "pdf_pdfplumber.extract.complete",
        symbol=symbol,
        fiscal_year=fiscal_year,
        metrics_extracted=sum(
            1
            for v in (
                extract.nim,
                extract.npl_ratio,
                extract.car,
                extract.casa_ratio,
                extract.cost_to_income,
                extract.nii,
                extract.advances,
                extract.deposits,
            )
            if v is not None
        ),
    )
    return extract
