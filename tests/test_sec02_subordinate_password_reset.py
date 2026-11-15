import pytest
from fastapi import HTTPException, BackgroundTasks
from model.Stakeholder import Stakeholder
from schema.stakeholder import AdminResetPasswordRequest
from repository.password import admin_reset_worker_password
from utils.hasher import hashPwd, verifyPwd

@pytest.mark.asyncio
async def test_subordinate_cannot_reset_admin_password():
    """
    SEC-02 Reproduction Test:
    A worker with `can_add_others` permission in Shop Alpha attempts to
    reset the password of the Shop Alpha 'admin' (store owner).
    The system MUST reject this with HTTP 403 Forbidden.
    """
    # 1. Create store admin (owner)
    admin_owner = Stakeholder(
        worker_name="Owner Alice",
        worker_shop_name="Shop Alpha",
        worker_role="admin",
        worker_email="owner@alpha.com",
        worker_hashed_password=hashPwd("OwnerPass123!"),
    )
    await admin_owner.insert()

    # 2. Create subordinate worker who has `can_add_others`
    cashier = Stakeholder(
        worker_name="Cashier Bob",
        worker_shop_name="Shop Alpha",
        worker_role="worker",
        worker_email="bob@alpha.com",
        worker_hashed_password=hashPwd("CashierPass123!"),
        permissions={"can_add_others": True},
    )
    await cashier.insert()

    # 3. Cashier attempts to reset Store Owner's password
    payload = AdminResetPasswordRequest(
        new_password="HackedPassword123!",
        reason="Takeover attempt",
        send_sms=False,
    )
    bg_tasks = BackgroundTasks()

    # This MUST raise HTTP 403 Forbidden
    with pytest.raises(HTTPException) as exc_info:
        await admin_reset_worker_password(
            target_worker_id=str(admin_owner.id),
            payload=payload,
            admin_id=str(cashier.id),
            background_tasks=bg_tasks,
        )

    assert exc_info.value.status_code == 403
    assert "admin" in exc_info.value.detail.lower()

    # Verify admin password was NOT changed
    reloaded_admin = await Stakeholder.get(admin_owner.id)
    assert verifyPwd("OwnerPass123!", reloaded_admin.worker_hashed_password) is True
    assert verifyPwd("HackedPassword123!", reloaded_admin.worker_hashed_password) is False


@pytest.mark.asyncio
async def test_admin_can_reset_regular_worker_password():
    """
    Store admin MUST be able to reset a subordinate worker's password.
    """
    admin_owner = Stakeholder(
        worker_name="Owner Alice",
        worker_shop_name="Shop Alpha",
        worker_role="admin",
        worker_email="owner2@alpha.com",
        worker_hashed_password=hashPwd("OwnerPass123!"),
    )
    await admin_owner.insert()

    worker = Stakeholder(
        worker_name="Cashier Charlie",
        worker_shop_name="Shop Alpha",
        worker_role="worker",
        worker_email="charlie@alpha.com",
        worker_hashed_password=hashPwd("OldCharliePass123!"),
    )
    await worker.insert()

    payload = AdminResetPasswordRequest(
        new_password="NewCharliePass123!",
        reason="Forgot password",
        send_sms=False,
    )
    bg_tasks = BackgroundTasks()

    result = await admin_reset_worker_password(
        target_worker_id=str(worker.id),
        payload=payload,
        admin_id=str(admin_owner.id),
        background_tasks=bg_tasks,
    )

    assert "Password reset successfully" in result["message"]
    reloaded_worker = await Stakeholder.get(worker.id)
    assert verifyPwd("NewCharliePass123!", reloaded_worker.worker_hashed_password) is True


@pytest.mark.asyncio
async def test_super_admin_can_reset_admin_password():
    """
    Super Admin MUST be able to reset any shop admin's password.
    """
    super_admin = Stakeholder(
        worker_name="Platform Super",
        worker_shop_name="Platform",
        worker_role="super_admin",
        worker_email="super@nsesa.com",
        worker_hashed_password=hashPwd("SuperPass123!"),
    )
    await super_admin.insert()

    admin_owner = Stakeholder(
        worker_name="Owner Dave",
        worker_shop_name="Shop Beta",
        worker_role="admin",
        worker_email="dave@beta.com",
        worker_hashed_password=hashPwd("OldDavePass123!"),
    )
    await admin_owner.insert()

    payload = AdminResetPasswordRequest(
        new_password="NewDavePass123!",
        reason="Super Admin recovery",
        send_sms=False,
    )
    bg_tasks = BackgroundTasks()

    result = await admin_reset_worker_password(
        target_worker_id=str(admin_owner.id),
        payload=payload,
        admin_id=str(super_admin.id),
        background_tasks=bg_tasks,
    )

    assert "Password reset successfully" in result["message"]
    reloaded_admin = await Stakeholder.get(admin_owner.id)
    assert verifyPwd("NewDavePass123!", reloaded_admin.worker_hashed_password) is True


@pytest.mark.asyncio
async def test_cannot_self_reset_via_admin_endpoint():
    """
    Users must use /auth/change-password to update their own password,
    not the admin reset endpoint.
    """
    admin_owner = Stakeholder(
        worker_name="Owner Frank",
        worker_shop_name="Shop Gamma",
        worker_role="admin",
        worker_email="frank@gamma.com",
        worker_hashed_password=hashPwd("FrankPass123!"),
    )
    await admin_owner.insert()

    payload = AdminResetPasswordRequest(
        new_password="NewFrankPass123!",
        reason="Self reset attempt",
        send_sms=False,
    )
    bg_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as exc_info:
        await admin_reset_worker_password(
            target_worker_id=str(admin_owner.id),
            payload=payload,
            admin_id=str(admin_owner.id),
            background_tasks=bg_tasks,
        )

    assert exc_info.value.status_code == 400
    assert "own password" in exc_info.value.detail.lower()

