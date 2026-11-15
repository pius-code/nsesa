from fastapi import APIRouter, Depends, Query
from schema.inventory import InventoryCreate, InventoryUpdate
from repository.inventory import add_to_shop_inventory, update_inventory_item
from middleware.auth import admin_protected_route, super_admin_protected_route, get_current_user, require_permission
from schema.stakeholder import adminStakeholderCreateWorker, ShopImageUpdate, WorkerPermissionsUpdate
from schema.shop import ShopProfileUpdate
from repository.shop import get_shop_profile, update_shop_profile
from repository.stakeholder import (
    create_worker_by_admin,
    get_workers_by_shop,
    get_stakeholder_worker_shop_name,
    update_shop_image,
    get_all_shops,
    get_shop_details_for_super_admin,
    toggle_worker_status,
    delete_worker_by_admin,
    update_worker_permissions,
    migrate_permissions,
)

router = APIRouter(prefix="/api/v1", tags=["admin"])


@router.post("/add_to_inventory")
async def add_to_inventory(payload: InventoryCreate, user_id: str = Depends(require_permission("can_add_inventory"))):  # noqa
    """Save a new inventory item to the database (requires can_add_inventory)"""
    return await add_to_shop_inventory(payload, user_id)  # type: ignore


@router.patch("/inventory/update_stock/{inventory_id}")
async def restock_inventory(inventory_id: str, payload: InventoryUpdate, user_id: str = Depends(require_permission("can_update_stock"))):  # noqa
    """Update an inventory item — stock, price, name, SKU, and/or category (requires can_update_stock)""" # noqa
    return await update_inventory_item(inventory_id, payload, user_id)  # type: ignore # noqa


@router.post("/create_worker")
async def create_worker(payload: adminStakeholderCreateWorker, admin = Depends(require_permission("can_add_others"))):  # noqa
    """Create a new worker account (requires can_add_others)"""
    return await create_worker_by_admin(payload, admin)  # type: ignore


@router.patch("/add_shop_image")
async def add_shop_image(payload: ShopImageUpdate, admin=Depends(admin_protected_route)):  # noqa
    """Update the shop image for the logged-in admin"""
    return await update_shop_image(admin, payload)


@router.get("/all_shops")
async def all_shops(
    super_admin=Depends(super_admin_protected_route),  # noqa
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=10, ge=1, le=100),
    status: str | None = Query(default=None),
):
    """Super admin only — returns paginated shops with worker counts and optional status filter"""
    return await get_all_shops(page=page, limit=limit, status=status)



@router.get("/admin/shops/{shop_name}/details")
async def get_shop_details(
    shop_name: str,
    super_admin=Depends(super_admin_protected_route),
):
    """Super admin only — comprehensive details for a shop including branches, staff, and SMS usage"""
    return await get_shop_details_for_super_admin(shop_name)


@router.get("/shop_workers")
async def get_shop_workers(admin = Depends(require_permission("can_add_others"))): # noqa
    """Get all workers for the admin's shop (requires can_add_others)"""
    shop_name = await get_stakeholder_worker_shop_name(admin)
    if not shop_name:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Shop not found for this admin") # noqa
    return await get_workers_by_shop(shop_name)


@router.patch("/workers/{worker_id}/toggle-status")
async def toggle_worker(worker_id: str, admin=Depends(require_permission("can_add_others"))):
    """Toggle worker active / inactive status (requires can_add_others)"""
    return await toggle_worker_status(worker_id, admin)


@router.delete("/workers/{worker_id}")
async def delete_worker(worker_id: str, admin=Depends(require_permission("can_add_others"))):
    """Permanently delete a worker account from the shop (requires can_add_others)"""
    return await delete_worker_by_admin(worker_id, admin)


@router.get("/shop/profile")
async def get_my_shop_profile(admin=Depends(admin_protected_route)):
    """Get the logged-in admin's shop profile"""
    shop_name = await get_stakeholder_worker_shop_name(admin)
    if not shop_name:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Shop not found for this admin")
    return await get_shop_profile(shop_name)


@router.patch("/shop/profile")
async def update_my_shop_profile(payload: ShopProfileUpdate, admin=Depends(admin_protected_route)):
    """Update shop profile (name, logo, location, phone, description) with cascade rename support"""
    shop_name = await get_stakeholder_worker_shop_name(admin)
    if not shop_name:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Shop not found for this admin")
    return await update_shop_profile(shop_name, payload)


@router.patch("/workers/{worker_id}/permissions")
async def update_permissions(
    worker_id: str,
    payload: WorkerPermissionsUpdate,
    admin: str = Depends(admin_protected_route),
):
    """Update a worker's permissions and/or role label (requires admin or super_admin)."""
    return await update_worker_permissions(worker_id, admin, payload)


@router.post("/migrate-permissions")
async def run_permissions_migration(admin=Depends(super_admin_protected_route)):
    """One-time migration: backfill permissions for all existing workers. Super admin only."""
    return await migrate_permissions()


from pydantic import BaseModel
from typing import Optional
from core.maintenance import get_maintenance_status, set_maintenance_mode


class MaintenanceToggleRequest(BaseModel):
    is_maintenance: bool
    message: Optional[str] = None


@router.get("/system/maintenance")
async def public_maintenance_status():
    """Public unauthenticated endpoint — powers frontend maintenance detection"""
    return await get_maintenance_status(force_refresh=False)


@router.get("/admin/maintenance")
async def get_maintenance_mode(super_admin: str = Depends(super_admin_protected_route)):
    """Super admin only — check current maintenance mode status"""
    return await get_maintenance_status(force_refresh=True)


@router.post("/admin/maintenance")
async def toggle_maintenance(
    payload: MaintenanceToggleRequest,
    super_admin: str = Depends(super_admin_protected_route),
):
    """Super admin only — toggle maintenance mode switch on or off"""
    return await set_maintenance_mode(
        enabled=payload.is_maintenance,
        message=payload.message,
        admin_id=super_admin,
    )

