import pytest
from starlette.requests import Request
from fastapi import HTTPException
from model.Stakeholder import Stakeholder
from model.Shop import Shop
from middleware.auth import _resolve_stakeholder, require_permission
from helpers.auth import generate_token

def make_mock_request(user_payload: dict) -> Request:
    """Helper to construct a mock Starlette Request with decoded JWT user state"""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/create-transaction",
        "headers": [],
    }
    req = Request(scope)
    req.state.user = user_payload
    return req


@pytest.mark.asyncio
async def test_deactivated_worker_token_rejected_with_403():
    """
    SEC-03 Reproduction Test:
    A fired / deactivated worker attempts to make an API request with an unexpired JWT.
    The system MUST reject this with HTTP 403 Forbidden.
    """
    # 1. Create a deactivated employee (is_active=False)
    worker = Stakeholder(
        worker_name="Fired Cashier",
        worker_shop_name="Active Shop",
        worker_role="worker",
        worker_email="fired@shop.com",
        worker_hashed_password="hashed_pwd",
        is_active=False,
        permissions={"can_sell": True},
    )
    await worker.insert()

    # 2. Worker presents their valid, unexpired JWT
    req = make_mock_request({"sub": str(worker.id)})

    # 3. Guard check must reject deactivated worker
    with pytest.raises(HTTPException) as exc_info:
        await _resolve_stakeholder(req)

    assert exc_info.value.status_code == 403
    assert "deactivated" in exc_info.value.detail.lower()


@pytest.mark.asyncio
async def test_suspended_shop_worker_token_rejected_with_403():
    """
    When an entire shop is suspended or deleted by super admin,
    any staff token from that shop must be rejected with HTTP 403 Forbidden.
    """
    # 1. Create suspended shop
    shop = Shop(
        name="Suspended Boutique",
        status="suspended",
        status_reason="Non-payment of platform fees",
    )
    await shop.insert()

    worker = Stakeholder(
        worker_name="Suspended Worker",
        worker_shop_name="Suspended Boutique",
        worker_role="worker",
        worker_email="worker@suspended.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={"can_sell": True},
    )
    await worker.insert()

    req = make_mock_request({"sub": str(worker.id)})

    with pytest.raises(HTTPException) as exc_info:
        await _resolve_stakeholder(req)

    assert exc_info.value.status_code == 403
    assert "suspended" in exc_info.value.detail.lower()


@pytest.mark.asyncio
async def test_super_admin_bypasses_shop_suspension():
    """
    Platform Super Admins manage the platform and must never be locked out
    by individual shop statuses.
    """
    super_admin = Stakeholder(
        worker_name="Super Admin",
        worker_shop_name="Platform",
        worker_role="super_admin",
        worker_email="superadmin@nsesa.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
    )
    await super_admin.insert()

    req = make_mock_request({"sub": str(super_admin.id)})
    resolved = await _resolve_stakeholder(req)
    assert str(resolved.id) == str(super_admin.id)
