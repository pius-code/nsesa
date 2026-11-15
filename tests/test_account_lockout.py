import pytest
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from starlette.requests import Request
from model.Stakeholder import Stakeholder
from schema.stakeholder import StakeholderLogin
from routes.stakeholder import login_stakeholder
from utils.hasher import hashPwd


def make_mock_login_request() -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/login",
        "headers": [],
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_account_lockout_after_five_failed_attempts():
    """
    Verifies that 5 wrong password attempts lock the account for 15 minutes,
    returning HTTP 403.
    """
    user_email = "cashier_lockout@shop.com"
    correct_pass = "SecurePass123!"
    worker = Stakeholder(
        worker_name="Cashier Lockout",
        worker_shop_name="Lockout Test Shop",
        worker_role="worker",
        worker_email=user_email,
        worker_hashed_password=hashPwd(correct_pass),
        is_active=True,
    )
    await worker.insert()

    req = make_mock_login_request()

    # 1. First 4 failed attempts should return HTTP 401 with remaining count
    for attempt in range(1, 5):
        with pytest.raises(HTTPException) as exc_info:
            await login_stakeholder(
                req,
                StakeholderLogin(worker_email=user_email, worker_password="WrongPassword!"),
            )
        assert exc_info.value.status_code == 401
        expected_remaining = 5 - attempt
        assert f"{expected_remaining} attempt(s) remaining" in exc_info.value.detail

    # 2. 5th failed attempt must trigger 15-minute account lockout (HTTP 403)
    with pytest.raises(HTTPException) as exc_info:
        await login_stakeholder(
            req,
            StakeholderLogin(worker_email=user_email, worker_password="WrongPassword!"),
        )
    assert exc_info.value.status_code == 403
    assert "Account locked" in exc_info.value.detail
    assert "15 minutes" in exc_info.value.detail

    # Verify DB state
    db_worker = await Stakeholder.find_one(Stakeholder.worker_email == user_email)
    assert db_worker.failed_login_attempts == 5
    assert db_worker.locked_until is not None

    # 3. Subsequent attempt during lockout period (even with CORRECT password) must be rejected with HTTP 403
    with pytest.raises(HTTPException) as exc_info:
        await login_stakeholder(
            req,
            StakeholderLogin(worker_email=user_email, worker_password=correct_pass),
        )
    assert exc_info.value.status_code == 403
    assert "temporarily locked" in exc_info.value.detail


@pytest.mark.asyncio
async def test_account_lockout_expires_after_15_minutes():
    """
    Verifies that once the 15-minute lockout period has passed,
    the account unlocks and can log in successfully.
    """
    user_email = "expired_lock@shop.com"
    correct_pass = "ValidPassword123!"
    past_time = datetime.now(timezone.utc) - timedelta(minutes=16)

    worker = Stakeholder(
        worker_name="Expired Lock User",
        worker_shop_name="Lockout Test Shop",
        worker_role="worker",
        worker_email=user_email,
        worker_hashed_password=hashPwd(correct_pass),
        is_active=True,
        failed_login_attempts=5,
        locked_until=past_time,
    )
    await worker.insert()

    req = make_mock_login_request()

    # Login with correct password after expiration should succeed
    res = await login_stakeholder(
        req,
        StakeholderLogin(worker_email=user_email, worker_password=correct_pass),
    )
    assert "access_token" in res

    # Verify failed_login_attempts was reset to 0 and locked_until cleared
    db_worker = await Stakeholder.find_one(Stakeholder.worker_email == user_email)
    assert db_worker.failed_login_attempts == 0
    assert db_worker.locked_until is None


@pytest.mark.asyncio
async def test_successful_login_resets_failed_attempts():
    """
    Verifies that a successful login resets the failed attempts counter.
    """
    user_email = "reset_counter@shop.com"
    correct_pass = "ResetCounter123!"

    worker = Stakeholder(
        worker_name="Counter User",
        worker_shop_name="Lockout Test Shop",
        worker_role="worker",
        worker_email=user_email,
        worker_hashed_password=hashPwd(correct_pass),
        is_active=True,
    )
    await worker.insert()

    req = make_mock_login_request()

    # 2 failed attempts
    for _ in range(2):
        with pytest.raises(HTTPException):
            await login_stakeholder(
                req,
                StakeholderLogin(worker_email=user_email, worker_password="Wrong"),
            )

    db_worker = await Stakeholder.find_one(Stakeholder.worker_email == user_email)
    assert db_worker.failed_login_attempts == 2

    # Successful login resets the counter
    res = await login_stakeholder(
        req,
        StakeholderLogin(worker_email=user_email, worker_password=correct_pass),
    )
    assert "access_token" in res

    db_worker = await Stakeholder.find_one(Stakeholder.worker_email == user_email)
    assert db_worker.failed_login_attempts == 0
