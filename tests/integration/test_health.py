import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_check_ok(client: AsyncClient) -> None:
    response = await client.get("/analyzer/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["db"] == "connected"
    assert data["version"] == "0.1.0"
