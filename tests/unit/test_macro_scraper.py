"""Unit tests for app/scrapers/macro.py and the macro functions in ingest.py.

All HTTP calls are mocked — no network access required.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.scrapers.macro import (
    MacroCpiResult,
    MacroFxResult,
    MacroRateResult,
    _parse_pbs_cpi_xml,
    _parse_sbp_fx_html,
    _parse_sbp_html,
    fetch_pkr_usd,
)


# ---------------------------------------------------------------------------
# HTML/XML fixture helpers
# ---------------------------------------------------------------------------

_SBP_HTML = """
<html><body>
<div class="box d-flex flex-column">
    <h5>SBP Policy Rate & Interest Rate Corridor Facilities</h5>
    <div class="d-flex align-items-center gap-2 mt-auto">
        <span>SBP Policy Rate</span><span>13.00%</span><span>p.a.</span>
    </div>
</div>
<div>
    <span>Mpc Announced</span>
    <span>Policy Decision On January 27, 2025</span>
</div>
</body></html>
"""

_PBS_CPI_XML = b"""<?xml version='1.0' encoding='UTF-8'?>
<message:StructureSpecificData
    xmlns:message="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"
    xmlns:ss="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/data/structurespecific">
<message:DataSet>
<ss:Series INDICATOR="PCPI_IX">
  <ss:Obs TIME_PERIOD="2024-01" OBS_VALUE="230.00"/>
  <ss:Obs TIME_PERIOD="2024-02" OBS_VALUE="232.00"/>
  <ss:Obs TIME_PERIOD="2024-03" OBS_VALUE="234.00"/>
  <ss:Obs TIME_PERIOD="2024-04" OBS_VALUE="236.00"/>
  <ss:Obs TIME_PERIOD="2024-05" OBS_VALUE="238.00"/>
  <ss:Obs TIME_PERIOD="2024-06" OBS_VALUE="240.00"/>
  <ss:Obs TIME_PERIOD="2024-07" OBS_VALUE="242.00"/>
  <ss:Obs TIME_PERIOD="2024-08" OBS_VALUE="244.00"/>
  <ss:Obs TIME_PERIOD="2024-09" OBS_VALUE="246.00"/>
  <ss:Obs TIME_PERIOD="2024-10" OBS_VALUE="248.00"/>
  <ss:Obs TIME_PERIOD="2024-11" OBS_VALUE="250.00"/>
  <ss:Obs TIME_PERIOD="2024-12" OBS_VALUE="252.00"/>
  <ss:Obs TIME_PERIOD="2025-01" OBS_VALUE="253.00"/>
  <ss:Obs TIME_PERIOD="2025-02" OBS_VALUE="255.80"/>
  <ss:Obs TIME_PERIOD="2025-03" OBS_VALUE="257.40"/>
  <ss:Obs TIME_PERIOD="2025-04" OBS_VALUE="259.60"/>
  <ss:Obs TIME_PERIOD="2025-05" OBS_VALUE="261.80"/>
</ss:Series>
</message:DataSet>
</message:StructureSpecificData>
"""

_SBP_FX_HTML = """
<html><body>
<div>
    <h5 class="text-white mt-2">As on 02- July - 2025</h5>
    <div class="mt-4 mt-lg-auto">
        <span>M2M Revaluation Rate</span>
        <h4>278.1537</h4>
    </div>
    <div>
        <span>Weighted Average Rate</span>
        <span>BID</span><h4>277.8714</h4>
        <span>Offer</span><h4>278.3018</h4>
    </div>
</div>
</body></html>
"""


# ---------------------------------------------------------------------------
# AC 1 — fetch_pkr_usd with mocked response → correct Decimal
# ---------------------------------------------------------------------------

class TestFetchPkrUsd:
    async def test_success_returns_correct_decimal(self) -> None:
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.text = _SBP_FX_HTML

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.scrapers.macro.httpx.AsyncClient", return_value=mock_client):
            result = await fetch_pkr_usd()

        assert result is not None
        assert result.pkr_per_usd == Decimal("278.1537")
        assert result.rate_date == date(2025, 7, 2)

    async def test_http_error_returns_none(self) -> None:
        import httpx

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=httpx.RequestError("connection refused")
        )
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.scrapers.macro.httpx.AsyncClient", return_value=mock_client):
            result = await fetch_pkr_usd()

        assert result is None

    async def test_unparseable_html_returns_none(self) -> None:
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.text = "<html><body><p>No useful data here.</p></body></html>"

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.scrapers.macro.httpx.AsyncClient", return_value=mock_client):
            result = await fetch_pkr_usd()

        assert result is None


# ---------------------------------------------------------------------------
# HTML/XML parser unit tests (no network)
# ---------------------------------------------------------------------------

class TestParseSbpHtml:
    def test_extracts_rate_and_date(self) -> None:
        rate, eff_date = _parse_sbp_html(_SBP_HTML)
        assert rate == Decimal("13.00")
        assert eff_date == date(2025, 1, 27)

    def test_raises_on_unparseable_html(self) -> None:
        with pytest.raises(ValueError, match="Could not find"):
            _parse_sbp_html("<html><body><p>No useful data here.</p></body></html>")


class TestParsePbsCpiXml:
    def test_computes_yoy_and_mom(self) -> None:
        yoy, mom, ref = _parse_pbs_cpi_xml(_PBS_CPI_XML)
        # YoY: (261.80 - 238.00) / 238.00 * 100 = 10.0
        assert yoy == Decimal("10.0")
        # MoM: (261.80 - 259.60) / 259.60 * 100 = 0.85...
        assert mom == Decimal("0.85")
        assert ref == date(2025, 5, 1)

    def test_raises_on_invalid_xml(self) -> None:
        with pytest.raises(ValueError, match="not valid XML"):
            _parse_pbs_cpi_xml(b"<not-valid-xml")

    def test_raises_on_insufficient_data(self) -> None:
        xml = b"""<?xml version='1.0'?>
        <root><Series INDICATOR="PCPI_IX">
            <Obs TIME_PERIOD="2025-01" OBS_VALUE="100"/>
        </Series></root>"""
        with pytest.raises(ValueError, match="Not enough CPI data"):
            _parse_pbs_cpi_xml(xml)


class TestParseSbpFxHtml:
    def test_extracts_rate_and_date(self) -> None:
        rate, rate_date = _parse_sbp_fx_html(_SBP_FX_HTML)
        assert rate == Decimal("278.1537")
        assert rate_date == date(2025, 7, 2)

    def test_raises_on_missing_rate(self) -> None:
        with pytest.raises(ValueError, match="M2M Revaluation Rate"):
            _parse_sbp_fx_html("<html><body><h5>As on 02- Jul - 2025</h5></body></html>")

    def test_raises_on_missing_date(self) -> None:
        with pytest.raises(ValueError, match="exchange rate date"):
            _parse_sbp_fx_html("<html><body>M2M Revaluation Rate 278.00</body></html>")


# ---------------------------------------------------------------------------
# AC 2 — ingest_macro with all three mocked → single upsert
# ---------------------------------------------------------------------------

class TestIngestMacro:
    async def test_all_succeed_executes_single_upsert(self) -> None:
        from app.services.ingest import ingest_macro

        mock_rate = MacroRateResult(
            rate=Decimal("13.0"),
            effective_date=date(2025, 1, 27),
            source_url="https://www.sbp.org.pk/ecodata/kibor.asp",
        )
        mock_cpi = MacroCpiResult(
            cpi_yoy=Decimal("3.5"),
            cpi_mom=Decimal("0.2"),
            reference_month=date(2025, 5, 1),
        )
        mock_fx = MacroFxResult(pkr_per_usd=Decimal("282.45"), rate_date=date(2025, 6, 27))

        db = AsyncMock()
        db.execute = AsyncMock()
        db.flush = AsyncMock()

        with (
            patch("app.services.ingest.fetch_policy_rate", AsyncMock(return_value=mock_rate)),
            patch("app.services.ingest.fetch_cpi", AsyncMock(return_value=mock_cpi)),
            patch("app.services.ingest.fetch_pkr_usd", AsyncMock(return_value=mock_fx)),
        ):
            await ingest_macro(db)

        db.execute.assert_called_once()
        db.flush.assert_called_once()

    # -----------------------------------------------------------------------
    # AC 3 — partial failure: one fetcher raises, others still persisted
    # -----------------------------------------------------------------------

    async def test_policy_rate_failure_still_upserts_cpi_and_fx(self) -> None:
        from app.services.ingest import ingest_macro

        mock_cpi = MacroCpiResult(
            cpi_yoy=Decimal("3.5"),
            cpi_mom=Decimal("0.2"),
            reference_month=date(2025, 5, 1),
        )
        mock_fx = MacroFxResult(pkr_per_usd=Decimal("282.45"), rate_date=date(2025, 6, 27))

        db = AsyncMock()
        db.execute = AsyncMock()
        db.flush = AsyncMock()

        with (
            patch(
                "app.services.ingest.fetch_policy_rate",
                AsyncMock(side_effect=RuntimeError("SBP unreachable")),
            ),
            patch("app.services.ingest.fetch_cpi", AsyncMock(return_value=mock_cpi)),
            patch("app.services.ingest.fetch_pkr_usd", AsyncMock(return_value=mock_fx)),
        ):
            # Must not raise even though policy_rate failed
            await ingest_macro(db)

        db.execute.assert_called_once()
        db.flush.assert_called_once()

    async def test_all_fetchers_fail_still_upserts_date_only(self) -> None:
        from app.services.ingest import ingest_macro

        db = AsyncMock()
        db.execute = AsyncMock()
        db.flush = AsyncMock()

        with (
            patch(
                "app.services.ingest.fetch_policy_rate",
                AsyncMock(side_effect=RuntimeError("down")),
            ),
            patch(
                "app.services.ingest.fetch_cpi",
                AsyncMock(side_effect=RuntimeError("down")),
            ),
            patch("app.services.ingest.fetch_pkr_usd", AsyncMock(return_value=None)),
        ):
            await ingest_macro(db)

        # A row with all-NULL metrics still upserted (date-only slot preserved)
        db.execute.assert_called_once()
        db.flush.assert_called_once()

    async def test_partial_failure_conflict_set_skips_null_columns(self) -> None:
        """Failed fetchers must not wipe existing columns on ON CONFLICT."""
        from app.services.ingest import _macro_conflict_update_set

        row = {
            "snapshot_date": date(2025, 6, 27),
            "sbp_policy_rate": None,
            "cpi_yoy": Decimal("3.5"),
            "cpi_mom": Decimal("0.2"),
            "pkr_usd": Decimal("282.45"),
        }
        update_set = _macro_conflict_update_set(row)
        assert "sbp_policy_rate" not in update_set
        assert update_set["cpi_yoy"] == Decimal("3.5")
        assert update_set["pkr_usd"] == Decimal("282.45")
        assert "snapshot_date" not in update_set


# ---------------------------------------------------------------------------
# PKR upsert copy-forward
# ---------------------------------------------------------------------------


class TestUpsertPkrUsd:
    async def test_copies_forward_sbp_and_cpi_from_prior_row(self) -> None:
        from app.models.macro_snapshot import MacroSnapshot
        from app.services.ingest import upsert_pkr_usd

        prior = MacroSnapshot()
        prior.snapshot_date = date(2025, 6, 26)
        prior.sbp_policy_rate = Decimal("13.0")
        prior.cpi_yoy = Decimal("3.5")
        prior.cpi_mom = Decimal("0.2")
        prior.pkr_usd = Decimal("280.00")

        prior_result = MagicMock()
        prior_result.scalar_one_or_none.return_value = prior
        today_result = MagicMock()
        today_result.scalar_one_or_none.return_value = None

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[prior_result, today_result, MagicMock()])
        db.flush = AsyncMock()

        row = await upsert_pkr_usd(db, Decimal("282.45"))

        assert row["pkr_usd"] == Decimal("282.45")
        assert row["sbp_policy_rate"] == Decimal("13.0")
        assert row["cpi_yoy"] == Decimal("3.5")
        assert row["cpi_mom"] == Decimal("0.2")
        assert db.execute.await_count == 3
        db.flush.assert_awaited_once()

    async def test_preserves_today_sbp_when_re_running_pkr(self) -> None:
        from app.models.macro_snapshot import MacroSnapshot
        from app.services.ingest import upsert_pkr_usd

        today_existing = MacroSnapshot()
        today_existing.snapshot_date = date.today()
        today_existing.sbp_policy_rate = Decimal("12.5")
        today_existing.cpi_yoy = Decimal("4.0")
        today_existing.cpi_mom = Decimal("0.1")
        today_existing.pkr_usd = Decimal("281.00")

        prior_result = MagicMock()
        prior_result.scalar_one_or_none.return_value = None
        today_result = MagicMock()
        today_result.scalar_one_or_none.return_value = today_existing

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[prior_result, today_result, MagicMock()])
        db.flush = AsyncMock()

        row = await upsert_pkr_usd(db, Decimal("283.00"))

        assert row["pkr_usd"] == Decimal("283.00")
        assert row["sbp_policy_rate"] == Decimal("12.5")
        assert row["cpi_yoy"] == Decimal("4.0")


# ---------------------------------------------------------------------------
# AC 4 — get_latest_macro returns most recent row
# ---------------------------------------------------------------------------

class TestGetLatestMacro:
    async def test_returns_most_recent_snapshot(self) -> None:
        from app.models.macro_snapshot import MacroSnapshot
        from app.services.ingest import get_latest_macro

        snapshot = MacroSnapshot()
        snapshot.id = 1
        snapshot.snapshot_date = date(2025, 6, 27)
        snapshot.sbp_policy_rate = Decimal("13.0")
        snapshot.cpi_yoy = Decimal("3.5")
        snapshot.cpi_mom = Decimal("0.2")
        snapshot.pkr_usd = Decimal("282.45")

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = snapshot

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mock_result)

        result = await get_latest_macro(db)

        assert result is snapshot
        assert result.snapshot_date == date(2025, 6, 27)
        assert result.pkr_usd == Decimal("282.45")

    async def test_returns_none_when_table_empty(self) -> None:
        from app.services.ingest import get_latest_macro

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mock_result)

        result = await get_latest_macro(db)

        assert result is None
