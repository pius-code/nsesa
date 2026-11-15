import pytest
from httpx import AsyncClient, ASGITransport
from main import app


@pytest.mark.asyncio
async def test_rate_limiter_is_configured_and_enforces_429():
    """
    HARD-03 Reproduction Test:
    Verify that rate limiting middleware is attached to the FastAPI application
    and responds with HTTP 429 when thresholds are exceeded.
    """
    assert hasattr(app.state, "limiter"), "HARD-03 FLAW: app.state.limiter is not configured!"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Rapid-fire 15 requests to /api/v1/login
        responses = []
        for _ in range(15):
            res = await ac.post("/api/v1/login", json={"worker_email": "test@test.com", "worker_password": "pwd"})
            responses.append(res.status_code)

        # At least one request must be throttled with HTTP 429 Too Many Requests
        assert 429 in responses, f"HARD-03 FLAW: No requests were rate limited! Responses: {responses}"
