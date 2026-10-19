from fastapi import APIRouter, Depends, Body
from schema.shop import ShopStatusRequest
from repository.shop import suspend_shop, delete_shop, reactivate_shop
from middleware.auth import super_admin_protected_route

router = APIRouter(prefix="/api/v1/shops", tags=["shop"])


@router.post("/{shop_name}/suspend")
async def suspend(
    shop_name: str,
    payload: ShopStatusRequest,
    super_admin=Depends(super_admin_protected_route),
):
    """Super admin only — suspend a shop; every stakeholder there is blocked from logging in"""
    return await suspend_shop(shop_name, payload.reason, super_admin)


@router.post("/{shop_name}/delete")
async def delete(
    shop_name: str,
    payload: ShopStatusRequest = Body(default=None),
    super_admin=Depends(super_admin_protected_route),
):
    """Super admin only — soft delete a shop; data is kept, login is blocked"""
    reason = payload.reason if payload and payload.reason else "Deleted by Super Admin"
    return await delete_shop(shop_name, reason, super_admin)


@router.delete("/{shop_name}")
async def delete_rest(
    shop_name: str,
    payload: ShopStatusRequest = Body(default=None),
    super_admin=Depends(super_admin_protected_route),
):
    """Super admin only — soft delete a shop via HTTP DELETE"""
    reason = payload.reason if payload and payload.reason else "Deleted by Super Admin"
    return await delete_shop(shop_name, reason, super_admin)


@router.post("/{shop_name}/reactivate")
async def reactivate(
    shop_name: str,
    super_admin=Depends(super_admin_protected_route),
):
    """Super admin only — restore a suspended or deleted shop"""
    return await reactivate_shop(shop_name, super_admin)

