from unittest.mock import patch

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
