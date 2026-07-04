import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_trigger_sync_companies_returns_polling_div(client: AsyncClient) -> None:
    """Trigger endpoint must return 200 HTML with the HTMX polling div."""
    response = await client.post("/analyzer/pipeline/trigger/sync-companies")
    assert response.status_code == 200
    assert "hx-get" in response.text
    assert "sync-log" in response.text or "job-" in response.text
