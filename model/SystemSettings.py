from beanie import Document, before_event, Replace, Insert, SaveChanges
from datetime import datetime, timezone
from typing import Optional


class SystemSettings(Document):
    key: str = "global_settings"
    is_maintenance_mode: bool = False
    maintenance_message: str = "Sorry, we are currently under maintenance. Please check back shortly."
    maintenance_enabled_at: Optional[datetime] = None
    maintenance_enabled_by: Optional[str] = None
    updated_at: datetime = datetime.now(timezone.utc)

    @before_event([Replace, Insert, SaveChanges])
    def update_timestamp(self):
        self.updated_at = datetime.now(timezone.utc)

    class Settings:
        name = "system_settings"
