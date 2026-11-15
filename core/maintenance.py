import time
from datetime import datetime, timezone
from typing import Optional
from model.SystemSettings import SystemSettings

_maintenance_cache = {
    "is_maintenance": False,
    "message": "Sorry, we are currently under maintenance. Please check back shortly.",
    "enabled_at": None,
    "last_checked": 0.0,
}

CACHE_TTL_SECONDS = 15.0  # Synchronize across multi-instance nodes every 15s


async def get_maintenance_status(force_refresh: bool = False) -> dict:
    """Fetch current maintenance mode status with memory caching"""
    now = time.time()
    if not force_refresh and (now - _maintenance_cache["last_checked"] < CACHE_TTL_SECONDS):
        return {
            "is_maintenance": _maintenance_cache["is_maintenance"],
            "message": _maintenance_cache["message"],
            "enabled_at": _maintenance_cache["enabled_at"],
        }

    try:
        settings = await SystemSettings.find_one(SystemSettings.key == "global_settings")
        if not settings:
            settings = SystemSettings(key="global_settings", is_maintenance_mode=False)
            await settings.insert()

        _maintenance_cache["is_maintenance"] = settings.is_maintenance_mode
        _maintenance_cache["message"] = (
            settings.maintenance_message
            or "Sorry, we are currently under maintenance. Please check back shortly."
        )
        _maintenance_cache["enabled_at"] = (
            settings.maintenance_enabled_at.isoformat()
            if settings.maintenance_enabled_at
            else None
        )
        _maintenance_cache["last_checked"] = now
    except Exception:
        # Fallback to existing cache if DB is starting up
        pass

    return {
        "is_maintenance": _maintenance_cache["is_maintenance"],
        "message": _maintenance_cache["message"],
        "enabled_at": _maintenance_cache["enabled_at"],
    }


def is_maintenance_active_cached() -> bool:
    """Fast synchronous check for middleware request filtering"""
    return bool(_maintenance_cache.get("is_maintenance", False))


def get_cached_maintenance_message() -> str:
    """Fast message retrieval for 503 response"""
    return _maintenance_cache.get(
        "message",
        "Sorry, we are currently under maintenance. Please check back shortly.",
    )


async def set_maintenance_mode(
    enabled: bool,
    message: Optional[str] = None,
    admin_id: Optional[str] = None,
) -> dict:
    """Flip the maintenance switch (Super Admin only)"""
    settings = await SystemSettings.find_one(SystemSettings.key == "global_settings")
    if not settings:
        settings = SystemSettings(key="global_settings")

    now_utc = datetime.now(timezone.utc)
    settings.is_maintenance_mode = enabled
    if message and message.strip():
        settings.maintenance_message = message.strip()
    if enabled:
        settings.maintenance_enabled_at = now_utc
        settings.maintenance_enabled_by = admin_id
    else:
        settings.maintenance_enabled_at = None

    await settings.save()

    # Immediately refresh cache
    _maintenance_cache["is_maintenance"] = settings.is_maintenance_mode
    _maintenance_cache["message"] = settings.maintenance_message
    _maintenance_cache["enabled_at"] = (
        settings.maintenance_enabled_at.isoformat()
        if settings.maintenance_enabled_at
        else None
    )
    _maintenance_cache["last_checked"] = time.time()

    return {
        "is_maintenance": settings.is_maintenance_mode,
        "message": settings.maintenance_message,
        "enabled_at": _maintenance_cache["enabled_at"],
        "updated_at": settings.updated_at.isoformat() if settings.updated_at else None,
    }


async def reset_maintenance_state():
    """Reset maintenance mode state to off (used for tests and emergency recovery)"""
    _maintenance_cache["is_maintenance"] = False
    _maintenance_cache["message"] = (
        "Sorry, we are currently under maintenance. Please check back shortly."
    )
    _maintenance_cache["enabled_at"] = None
    _maintenance_cache["last_checked"] = time.time()
    try:
        settings = await SystemSettings.find_one(SystemSettings.key == "global_settings")
        if settings:
            settings.is_maintenance_mode = False
            settings.maintenance_enabled_at = None
            await settings.save()
    except Exception:
        pass

