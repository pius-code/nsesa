import os
import pytest
from jose import jwt
from datetime import datetime, timedelta, timezone
from starlette.requests import Request
from starlette.responses import JSONResponse
from helpers.auth import generate_token, extract_id_from_token
from middleware.auth import verify_token_middleware


def test_missing_or_none_jwt_secret_raises_runtime_error(monkeypatch):
    """
    SEC-04 Reproduction Test:
    When JWT_SECRET_KEY is unset or set to empty / 'None',
    the system must refuse to generate tokens with fallback string 'None'
    and instead raise a RuntimeError.
    """
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    # Calling generate_token with no secret must fail fast
    with pytest.raises(RuntimeError) as exc_info:
        generate_token("worker_123")

    assert "JWT_SECRET_KEY" in str(exc_info.value)


@pytest.mark.asyncio
async def test_attacker_forged_none_secret_token_is_rejected(monkeypatch):
    """
    SEC-04 Reproduction Test:
    An attacker attempts to sign a JWT using the literal string 'None' as the key.
    Even if the server had a missing secret, it must never accept tokens
    signed with key 'None'.
    """
    # Forge a token with secret "None"
    expire = datetime.now(timezone.utc) + timedelta(days=1)
    forged_token = jwt.encode({"sub": "victim_admin_id", "exp": expire}, "None", algorithm="HS256")

    # Set server env to have no secret
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    # extract_id_from_token must return None / fail, not accept "None" as the key
    extracted = extract_id_from_token(forged_token)
    assert extracted is None

    # Middleware check
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/protected-endpoint",
        "headers": [(b"authorization", f"Bearer {forged_token}".encode())],
    }
    req = Request(scope)

    async def mock_next(request):
        return JSONResponse(status_code=200, content={"status": "ok"})

    resp = await verify_token_middleware(req, mock_next)
    # The request must NOT succeed with 200
    assert resp.status_code in (401, 500)
    assert not hasattr(req.state, "user")
