import pytest
from fastapi import HTTPException
from model.Stakeholder import Stakeholder
from schema.stakeholder import adminStakeholderCreateWorker, WorkerPermissionsUpdate, WorkerPermissions
from repository.stakeholder import create_worker_by_admin, update_worker_permissions


@pytest.mark.asyncio
async def test_subordinate_cannot_grant_unheld_permissions_when_creating_worker():
    """
    PRIV-01 Reproduction Test:
    Cashier Bob has permission 'can_add_others' and 'can_sell', but NOT 'can_manage_expenses' or 'can_view_all_reports'.
    Bob attempts to create a new worker and grant them 'can_manage_expenses': True.
    The system MUST reject this privilege escalation attempt with HTTP 403 Forbidden.
    """
    bob = Stakeholder(
        worker_name="Bob Cashier",
        worker_shop_name="Hardware Store",
        worker_role="worker",
        worker_email="bob@hardware.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={
            "can_sell": True,
            "can_add_others": True,
            "can_manage_expenses": False,
            "can_view_all_reports": False,
        },
    )
    await bob.insert()

    # Bob tries to create an account with can_manage_expenses
    payload = adminStakeholderCreateWorker(
        worker_name="Escalated Helper",
        worker_email="escalated@hardware.com",
        worker_phone="0241234567",
        worker_password="SecurePassword123!",
        permissions=WorkerPermissions(
            can_sell=True,
            can_manage_expenses=True,  # Bob does not have this!
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await create_worker_by_admin(payload, admin=str(bob.id))

    assert exc_info.value.status_code == 403
    assert "permission" in exc_info.value.detail.lower()


@pytest.mark.asyncio
async def test_non_admin_cannot_update_worker_permissions():
    """
    PRIV-01 Reproduction Test:
    A worker with can_add_others attempts to modify another worker's permissions
    via update_worker_permissions. The system MUST reject this with HTTP 403 Forbidden
    because only store admins/super admins can elevate existing accounts.
    """
    bob = Stakeholder(
        worker_name="Bob Cashier",
        worker_shop_name="Hardware Store",
        worker_role="worker",
        worker_email="bob2@hardware.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={"can_add_others": True, "can_sell": True},
    )
    await bob.insert()

    coworker = Stakeholder(
        worker_name="Charlie Junior",
        worker_shop_name="Hardware Store",
        worker_role="worker",
        worker_email="charlie@hardware.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={"can_sell": True},
    )
    await coworker.insert()

    payload = WorkerPermissionsUpdate(
        permissions=WorkerPermissions(
            can_sell=True,
            can_view_all_reports=True,
            can_manage_expenses=True,
        )
    )

    with pytest.raises(HTTPException) as exc_info:
        await update_worker_permissions(
            worker_id=str(coworker.id),
            admin_id=str(bob.id),
            payload=payload,
        )

    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_store_admin_can_update_worker_permissions():
    """
    Store admin legitimately manages and updates staff permissions.
    """
    admin = Stakeholder(
        worker_name="Store Owner",
        worker_shop_name="Hardware Store 2",
        worker_role="admin",
        worker_email="owner@hardware2.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
    )
    await admin.insert()

    staff = Stakeholder(
        worker_name="Staff Member",
        worker_shop_name="Hardware Store 2",
        worker_role="worker",
        worker_email="staff@hardware2.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={"can_sell": True},
    )
    await staff.insert()

    payload = WorkerPermissionsUpdate(
        permissions=WorkerPermissions(
            can_sell=True,
            can_manage_expenses=True,
        )
    )

    res = await update_worker_permissions(
        worker_id=str(staff.id),
        admin_id=str(admin.id),
        payload=payload,
    )
    assert res is not None
    updated = await Stakeholder.get(staff.id)
    assert updated.permissions.get("can_manage_expenses") is True
