from unittest.mock import patch

import asyncio
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_trigger_sync_companies_returns_polling_div(client: AsyncClient) -> None:
    """Trigger endpoint must return 200 HTML with the HTMX polling div."""

    async def _noop(job_id: str) -> None:
        pass

    with patch("app.api.pipeline._bg_sync_companies", new=_noop):
        response = await client.post("/analyzer/pipeline/trigger/sync-companies")

    assert response.status_code == 200
    assert 'id="job-' in response.text
    assert "hx-get" in response.text


@pytest.mark.asyncio
async def test_trigger_external_returns_json_immediately(client: AsyncClient) -> None:
    """Ticklore Refresh All uses JSON fire-and-forget external refresh."""

    async def _noop(job_id: str) -> None:
        pass

    with patch("app.api.pipeline._bg_external", new=_noop):
        response = await client.post("/analyzer/pipeline/trigger/external")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "triggered"
    assert "job_id" in data
    assert len(data["job_id"]) == 36


@pytest.mark.asyncio
async def test_trigger_fundamentals_json_returns_job_id(client: AsyncClient) -> None:
    async def _noop(job_id: str, **kwargs: object) -> None:
        pass

    with patch("app.api.pipeline._bg_fundamentals_refresh", new=_noop):
        response = await client.post(
            "/analyzer/pipeline/trigger/fundamentals/json",
            json={"force": True, "rescore": True},
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "triggered"
    assert len(data["job_id"]) == 36


@pytest.mark.asyncio
async def test_trigger_external_skips_when_already_complete_today(
    client: AsyncClient,
) -> None:
    """Second Refresh All on the same day should finish quickly."""

    async def _complete(job_id: str) -> None:
        from app.api.pipeline import _append, _finish

        _append(job_id, "External refresh already completed today — nothing to do.")
        _finish(job_id)

    with patch("app.api.pipeline._bg_external", new=_complete):
        response = await client.post("/analyzer/pipeline/trigger/external")

    assert response.status_code == 200
    job_id = response.json()["job_id"]

    # Allow background task to run
    await asyncio.sleep(0.05)

    job_response = await client.get(f"/analyzer/pipeline/job/{job_id}")
    assert job_response.status_code == 200
    assert job_response.json()["status"] == "done"
