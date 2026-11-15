from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime


class TransactionItemCreate(BaseModel):
    product_id: str
    product_name: str
    unit_price: float
    unit_cost: Optional[float] = 0.0
    quantity: int
    subtotal: float


class TransactionCreate(BaseModel):
    customer_name: Optional[str] = "customer"
    items: List[TransactionItemCreate]
    total_price: float
    discount: Optional[float] = 0.0
    tax: Optional[float] = 0.0
    customer_number: Optional[str] = None
    customer_email: Optional[str] = None
    client_id: Optional[str] = None
    payment_mode: Optional[str] = None
    processed_by: Optional[str] = "worker"  # worker name (derived authoritatively on backend)
    processed_by_id: Optional[str] = None
    branch_name: Optional[str] = None
    created_at: Optional[datetime] = None  # manual backdating of transactions
    send_sms: bool = False
    pay_later: bool = False  # open tab — saved as "pending", no payment mode/SMS yet # noqa
    note: Optional[str] = Field(None, example="No pepper, extra sugar-free syrup") # noqa


class TransactionActionRequest(BaseModel):
    """Used for delete and refund — every mutation to a completed sale must be justified.""" # noqa
    reason: str = Field(..., min_length=3, example="Customer cancelled order")


class TransactionEditRequest(BaseModel):
    reason: str = Field(..., min_length=3, example="Fixed customer phone number") # noqa
    customer_name: Optional[str] = None
    customer_number: Optional[str] = None
    customer_email: Optional[str] = None
    payment_mode: Optional[str] = None
    note: Optional[str] = None
    items: Optional[List[TransactionItemCreate]] = None


class ResendReceiptRequest(BaseModel):
    customer_number: str = Field(..., min_length=6, example="0244000000")


class CompletePaymentRequest(BaseModel):
    payment_mode: str = Field(..., example="cash")
    send_sms: bool = False


class AddItemsRequest(BaseModel):
    items: List[TransactionItemCreate]
    note: Optional[str] = None


class CustomerReviewCreate(BaseModel):
    ref: str = Field(..., min_length=4)
    rating: int = Field(..., ge=1, le=5)
    comment: Optional[str] = Field(None, max_length=1000)


class ShopReviewReply(BaseModel):
    reply: str = Field(..., min_length=1, max_length=1000)


class PublicReceiptItem(BaseModel):
    product_id: str
    product_name: str
    unit_price: float
    quantity: int
    subtotal: float


class PublicReceiptResponse(BaseModel):
    receipt_id: str
    at_shop: str
    shop_image: Optional[str] = None
    customer_name: str
    items: List[PublicReceiptItem]
    subtotal: Optional[float] = 0.0
    discount: Optional[float] = 0.0
    tax: Optional[float] = 0.0
    total_price: float
    payment_mode: Optional[str] = None
    status: str
    created_at: datetime
    branch_name: Optional[str] = None
    rating: Optional[int] = None
    review_comment: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    shop_reply: Optional[str] = None
    shop_replied_at: Optional[datetime] = None

