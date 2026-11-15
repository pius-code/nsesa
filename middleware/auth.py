from fastapi import Request, HTTPException, status, Depends
from fastapi.responses import JSONResponse
from jose import JWTError, jwt
import os
from dotenv import load_dotenv
from model.Stakeholder import Stakeholder
from beanie import PydanticObjectId

load_dotenv()

from helpers.auth import get_jwt_secret_key, get_jwt_algorithm, extract_id_from_token
from core.maintenance import is_maintenance_active_cached, get_cached_maintenance_message

PUBLIC_PATHS = [
    "/",
    "/docs",
    "/openapi.json",
    "/api/v1/login",
    "/api/v1/auth/forgot-password",
    "/api/v1/system/maintenance",
]


async def verify_token_middleware(request: Request, call_next):
    # 1. Maintenance Mode Gate: block non-superadmins when maintenance mode is active
    if is_maintenance_active_cached():
        exempt_paths = [
            "/api/v1/system/maintenance",
            "/docs",
            "/openapi.json",
            "/api/v1/login",
            "/",
        ]
        if request.method != "OPTIONS" and request.url.path not in exempt_paths:
            auth_header = request.headers.get("Authorization")
            is_super_admin = False
            if auth_header and auth_header.startswith("Bearer "):
                try:
                    token = auth_header.split(" ")[1]
                    sub = extract_id_from_token(token)
                    if sub:
                        user_obj = await Stakeholder.get(PydanticObjectId(sub))
                        if user_obj and user_obj.worker_role == "super_admin":
                            is_super_admin = True
                except Exception:
                    is_super_admin = False

            if not is_super_admin:
                return JSONResponse(
                    status_code=503,
                    content={
                        "detail": get_cached_maintenance_message(),
                        "maintenance_mode": True,
                    },
                )

    is_public_receipt = request.url.path.startswith("/api/v1/receipt/")
    is_public = request.url.path in PUBLIC_PATHS or is_public_receipt
    if request.method == "OPTIONS" or is_public:
        try:
            return await call_next(request)
        except Exception as e:
            print(f"[SERVER 500] Unhandled exception on public route {request.url.path}: {str(e)}")
            return JSONResponse(
                status_code=500,
                content={"detail": "An internal server error occurred. Please try again later."},
            )

    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        print(f"[AUTH 401] Path: {request.url.path} | Reason: Missing or invalid Authorization header (Header received: '{auth_header}')")
        return JSONResponse(
            status_code=401, content={"detail": "Missing or invalid token"}
        )

    token = auth_header.split(" ")[1]
    try:
        secret_key = get_jwt_secret_key()
        algorithm = get_jwt_algorithm()
        payload = jwt.decode(
            token, secret_key, algorithms=[algorithm]
        )
        request.state.user = payload
    except RuntimeError as e:
        print(f"[AUTH 500] Security configuration error: {str(e)}")
        return JSONResponse(
            status_code=500, content={"detail": "Authentication system misconfigured"}
        )
    except JWTError as e:
        print(f"[AUTH 401] Path: {request.url.path} | Reason: JWT decode failed ({str(e)})")
        return JSONResponse(
            status_code=401, content={"detail": "Invalid or expired token"}
        )

    try:
        response = await call_next(request)
        return response
    except Exception as e:
        print(f"[SERVER 500] Unhandled exception on {request.method} {request.url.path}: {str(e)}")
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred. Please try again later."},
        )


async def _resolve_stakeholder(request: Request) -> Stakeholder:
    """Internal helper — fetches & returns the full Stakeholder for the current JWT."""
    if hasattr(request.state, "stakeholder") and request.state.stakeholder is not None:
        return request.state.stakeholder

    if not hasattr(request.state, "user"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )
    user = request.state.user
    sub = user.get("sub")
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        stakeholder = await Stakeholder.get(PydanticObjectId(sub))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID format")
    if not stakeholder:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Worker not found")

    if not stakeholder.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has been deactivated. Please contact your store administrator.",
        )

    if stakeholder.worker_role != "super_admin":
        from repository.shop import get_shop_status
        shop = await get_shop_status(stakeholder.worker_shop_name)
        if shop and shop.status != "active":
            verb = "deleted" if shop.status == "deleted" else "suspended"
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Your shop has been {verb}. Please contact the administrator.",
            )

    request.state.stakeholder = stakeholder
    return stakeholder


async def get_current_user(request: Request) -> dict:
    """Extract current user from request state and enforce active account/shop status."""
    await _resolve_stakeholder(request)
    return request.state.user


async def get_current_user_optional(request: Request) -> dict | None:
    """Returns user if authenticated and active, None if not"""
    if not hasattr(request.state, "user"):
        return None
    try:
        await _resolve_stakeholder(request)
        return request.state.user
    except HTTPException:
        return None


async def admin_protected_route(request: Request) -> str:
    """Returns worker ID. Allows admins and super_admins only."""
    stakeholder = await _resolve_stakeholder(request)
    if stakeholder.worker_role not in ("admin", "super_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return str(stakeholder.id)


async def super_admin_protected_route(request: Request) -> str:
    """Returns worker ID. Allows super_admins only."""
    stakeholder = await _resolve_stakeholder(request)
    if stakeholder.worker_role != "super_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Super Admin access required",
        )
    return str(stakeholder.id)


def require_permission(perm: str):
    """
    FastAPI dependency factory for permission-based route guards.

    Usage:
        @router.post("/sell")
        async def sell(..., worker_id=Depends(require_permission("can_sell"))):
            ...

    Super admins bypass permission checks entirely.
    Admins always pass (their permissions dict has all flags True).
    Workers must have the specific flag set to True in their permissions.
    """
    async def _check(request: Request) -> str:
        stakeholder = await _resolve_stakeholder(request)
        # Admins and Super Admins bypass permission checks
        if stakeholder.worker_role in ("admin", "super_admin"):
            return str(stakeholder.id)
        # Check permission flag; fall back to False if field missing (old records)
        perms = stakeholder.permissions or {}
        if not perms.get(perm, False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You don't have permission to perform this action. Required: {perm.replace('_', ' ')}",
            )
        return str(stakeholder.id)
    return _check


def require_any_permission(*perms: str):
    """
    FastAPI dependency factory that passes if the user has ANY of the specified permissions.

    Usage:
        @router.get("/inventory")
        async def get_inventory(worker_id=Depends(require_any_permission("can_sell", "can_add_inventory", "can_update_stock"))):
            ...
    """
    async def _check(request: Request) -> str:
        stakeholder = await _resolve_stakeholder(request)
        # Admins and Super Admins bypass permission checks
        if stakeholder.worker_role in ("admin", "super_admin"):
            return str(stakeholder.id)
        user_perms = stakeholder.permissions or {}
        if not any(user_perms.get(p, False) for p in perms):
            readable = " or ".join(p.replace('_', ' ') for p in perms)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You don't have permission to perform this action. Required one of: {readable}",
            )
        return str(stakeholder.id)
    return _check


