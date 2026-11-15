import pytest
from starlette.requests import Request
from fastapi import HTTPException
from model.Stakeholder import Stakeholder
from schema.stakeholder import StakeholderLogin
from routes.stakeholder import login_stakeholder
from routes.admin import toggle_maintenance, public_maintenance_status, MaintenanceToggleRequest
from core.maintenance import is_maintenance_active_cached, reset_maintenance_state
from core.limiter import limiter
from utils.hasher import hashPwd


@pytest.mark.asyncio
async def test_maintenance_mode_toggle_and_enforcement():
    """
    Verifies that:
    1. Super admin can toggle maintenance mode ON.
    2. Non-superadmins are rejected on login with HTTP 503 during maintenance.
    3. Super admin can still login and access endpoints during maintenance.
    4. Turning maintenance mode OFF restores normal access.
    """
    limiter.reset()
    await reset_maintenance_state()
    try:
        # 1. Create a super admin and a regular cashier
        super_admin = Stakeholder(
            worker_name="Platform Super Admin",
            worker_shop_name="Platform",
            worker_role="super_admin",
            worker_email="superadmin_maint@nsesa.com",
            worker_hashed_password=hashPwd("SuperPass123!"),
            is_active=True,
        )
        await super_admin.insert()

        cashier = Stakeholder(
            worker_name="Cashier Bob",
            worker_shop_name="Bobs Shop",
            worker_role="worker",
            worker_email="cashier_maint@shop.com",
            worker_hashed_password=hashPwd("CashierPass123!"),
            is_active=True,
        )
        await cashier.insert()

        # Initially maintenance mode is OFF
        status = await public_maintenance_status()
        assert status["is_maintenance"] is False

        # 2. Super admin flips the switch ON
        toggle_res = await toggle_maintenance(
            payload=MaintenanceToggleRequest(
                is_maintenance=True,
                message="Sorry, we are under scheduled maintenance. Back in 10 minutes.",
            ),
            super_admin=str(super_admin.id),
        )
        assert toggle_res["is_maintenance"] is True
        assert is_maintenance_active_cached() is True

        # 3. Regular cashier login is blocked with HTTP 503
        req = Request({
            "type": "http",
            "method": "POST",
            "path": "/api/v1/login",
            "headers": [(b"x-forwarded-for", b"198.51.100.99")],
        })
        with pytest.raises(HTTPException) as exc_info:
            await login_stakeholder(
                req,
                StakeholderLogin(worker_email="cashier_maint@shop.com", worker_password="CashierPass123!"),
            )
        assert exc_info.value.status_code == 503
        assert "maintenance" in exc_info.value.detail.lower()

        # 4. Super Admin CAN still login during maintenance mode
        sa_login = await login_stakeholder(
            req,
            StakeholderLogin(worker_email="superadmin_maint@nsesa.com", worker_password="SuperPass123!"),
        )
        assert "access_token" in sa_login

        # 5. Super admin flips the switch OFF
        toggle_off = await toggle_maintenance(
            payload=MaintenanceToggleRequest(is_maintenance=False),
            super_admin=str(super_admin.id),
        )
        assert toggle_off["is_maintenance"] is False
        assert is_maintenance_active_cached() is False

        # 6. Cashier can now login normally
        cashier_login = await login_stakeholder(
            req,
            StakeholderLogin(worker_email="cashier_maint@shop.com", worker_password="CashierPass123!"),
        )
        assert "access_token" in cashier_login
    finally:
        await reset_maintenance_state()
        limiter.reset()
