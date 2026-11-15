from fastapi import APIRouter, HTTPException, Depends, Request
from datetime import datetime, timedelta, timezone
from core.limiter import limiter
from schema.stakeholder import StakeholderCreate, StakeholderLogin, StakeholderResponse, ProfileUpdateRequest # noqa
from repository.stakeholder import (
    create_stakeholder, get_Stakeholder_by_email, get_stakeholder_hashed_password,
    get_stakeholder_by_id, update_worker_profile,
) # noqa
from repository.shop import get_shop_status
from utils.hasher import verifyPwd
from helpers.auth import generate_token
from middleware.auth import super_admin_protected_route, get_current_user

router = APIRouter(prefix="/api/v1", tags=["stakeholder"])


@router.post("/registerme")
async def register_stakeholder(

    payload: StakeholderCreate,
    super_admin=Depends(super_admin_protected_route),
):  # noqa
    """Register a new stakeholder account"""
    return await create_stakeholder(payload)  # type: ignore


@router.post("/login")
@limiter.limit("10/minute")
async def login_stakeholder(request: Request, payload: StakeholderLogin):
    """Login stakeholder and return JWT token with account lockout protection"""
    stakeholder = await get_Stakeholder_by_email(payload.worker_email)
    if not stakeholder:
        raise HTTPException(status_code=404, detail="Stakeholder not found")

    now_utc = datetime.now(timezone.utc)

    # 0. Maintenance Mode Check: allow only super_admins during system maintenance
    from core.maintenance import is_maintenance_active_cached, get_cached_maintenance_message
    if is_maintenance_active_cached() and stakeholder.worker_role != "super_admin":
        raise HTTPException(
            status_code=503,
            detail=get_cached_maintenance_message(),
        )

    # 1. Enforce active account lockout
    if stakeholder.locked_until:
        locked_until_utc = (
            stakeholder.locked_until.replace(tzinfo=timezone.utc)
            if stakeholder.locked_until.tzinfo is None
            else stakeholder.locked_until
        )
        if locked_until_utc > now_utc:
            remaining_seconds = int((locked_until_utc - now_utc).total_seconds())
            remaining_minutes = max(1, (remaining_seconds + 59) // 60)
            raise HTTPException(
                status_code=403,
                detail=f"Account is temporarily locked due to 5 consecutive failed login attempts. Please try again in {remaining_minutes} minute(s).",
            )
        else:
            # 15 minutes expired, reset counter and clear lock
            stakeholder.failed_login_attempts = 0
            stakeholder.locked_until = None
            await stakeholder.save()

    # 2. Validate password with failed attempt tracking
    if not verifyPwd(payload.worker_password, str(stakeholder.worker_hashed_password)):
        attempts = (stakeholder.failed_login_attempts or 0) + 1
        stakeholder.failed_login_attempts = attempts
        if attempts >= 5:
            stakeholder.locked_until = now_utc + timedelta(minutes=15)
            await stakeholder.save()
            raise HTTPException(
                status_code=403,
                detail="Account locked. Too many failed login attempts (5/5). Please try again in 15 minutes.",
            )
        await stakeholder.save()
        remaining = 5 - attempts
        raise HTTPException(
            status_code=401,
            detail=f"Invalid credentials. {remaining} attempt(s) remaining before account lockout.",
        )

    # 3. Successful login: reset failed attempts & lockout
    if (stakeholder.failed_login_attempts or 0) > 0 or stakeholder.locked_until is not None:
        stakeholder.failed_login_attempts = 0
        stakeholder.locked_until = None
        await stakeholder.save()

    if not stakeholder.is_active:
        raise HTTPException(
            status_code=403,
            detail="Your account has been deactivated. Please contact your store administrator.",
        )

    # Super admins manage the platform and should never be locked out by shop status
    if stakeholder.worker_role != "super_admin":
        shop = await get_shop_status(stakeholder.worker_shop_name)
        if shop and shop.status != "active":
            verb = "deleted" if shop.status == "deleted" else "suspended"
            raise HTTPException(
                status_code=403,
                detail=f"Your shop has been {verb}. Please contact the administrator.", # noqa
            )

    token = generate_token(str(stakeholder.id))
    return {
        "access_token": token,
        "token_type": "bearer",
        "worker": StakeholderResponse(
            id=str(stakeholder.id),
            worker_name=stakeholder.worker_name,
            worker_shop_name=stakeholder.worker_shop_name,
            worker_branch_name=stakeholder.worker_branch_name,
            worker_role=stakeholder.worker_role,
            role_label=stakeholder.role_label or "",
            worker_email=stakeholder.worker_email,
            worker_phone=stakeholder.worker_phone,
            worker_shop_image=stakeholder.worker_shop_image,
            permissions=stakeholder.permissions or {},
            is_active=stakeholder.is_active,
            last_login=stakeholder.last_login,
            created_at=stakeholder.created_at,
            updated_at=stakeholder.updated_at,
        )
    }


@router.get("/me", response_model=StakeholderResponse)
async def get_me(user=Depends(get_current_user)):
    """Fetch the currently logged-in worker's latest profile and live permissions directly from the database"""
    return await get_stakeholder_by_id(user.get("sub"))


@router.get("/profile", response_model=StakeholderResponse)
async def get_profile(user=Depends(get_current_user)):
    """Fetch the currently logged-in worker's profile"""
    return await get_stakeholder_by_id(user.get("sub"))


@router.put("/profile", response_model=StakeholderResponse)
async def update_profile(
    payload: ProfileUpdateRequest,
    user=Depends(get_current_user)
):
    """Update profile details (phone number, and name if permitted)"""
    return await update_worker_profile(user.get("sub"), payload)



