# models/transaction.py
from beanie import Document, Indexed, before_event, Replace, Insert, SaveChanges # noqa
from datetime import datetime, timezone
from typing import Annotated, List
from pydantic import BaseModel
from pymongo import IndexModel, ASCENDING, DESCENDING


class TransactionItem(BaseModel):
    product_id: str
    product_name: str
    unit_price: float
    unit_cost: float = 0.0
    quantity: int
    subtotal: float


class Transaction(Document):
    customer_name: str
    items: List[TransactionItem]
    subtotal: float = 0.0
    discount: float = 0.0
    tax: float = 0.0
    total_price: float
    receipt_id: str | None = None
    shop_image: str | None = None
    customer_number: str | None = None
    customer_email: str | None = None
    client_id: str | None = None
    payment_mode: str | None = None
    note: str | None = None  # e.g. "no pepper, vegetarian, sugar-free"
    processed_by: Annotated[str, Indexed()]  # worker name
    processed_by_id: str | None = None
    status: str = "success"  # success | returned | rejected
    is_deleted: bool = False
    synced_at: datetime | None = None  # None means pending sync from local
    created_at: datetime = datetime.now(timezone.utc)
    updated_at: datetime = datetime.now(timezone.utc)
    at_shop: str
    branch_name: Annotated[str | None, Indexed()] = None
    ref_code: str | None = None
    rating: int | None = None
    review_comment: str | None = None
    reviewed_at: datetime | None = None
    shop_reply: str | None = None
    shop_replied_at: datetime | None = None

    @before_event([Replace, Insert, SaveChanges])
    def update_timestamp(self):
        self.updated_at = datetime.now(timezone.utc)

    class Settings:
        name = "transactions"
        indexes = [
            IndexModel([("receipt_id", ASCENDING)]),
            IndexModel([("at_shop", ASCENDING), ("is_deleted", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("at_shop", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("at_shop", ASCENDING), ("branch_name", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("at_shop", ASCENDING), ("client_id", ASCENDING)]),
        ]

