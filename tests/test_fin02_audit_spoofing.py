import pytest
from datetime import datetime, timezone, timedelta
from model.Stakeholder import Stakeholder
from model.Inventory import Inventory
from model.Transaction import Transaction
from schema.transaction import TransactionCreate, TransactionItemCreate
from repository.transaction import save_an_nsesa_transaction


@pytest.mark.asyncio
async def test_cashier_cannot_spoof_processed_by_or_id():
    """
    FIN-02 Reproduction Test:
    Cashier Eve calls create-transaction with her valid token (user_id = eve.id),
    but sends processed_by="Alice" and processed_by_id=alice.id in the payload.
    The server MUST enforce attribution to the authenticated user (Eve).
    """
    alice = Stakeholder(
        worker_name="Alice Honest",
        worker_shop_name="Attribution Shop",
        worker_role="worker",
        worker_email="alice@attr.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
    )
    await alice.insert()

    eve = Stakeholder(
        worker_name="Eve Sneaky",
        worker_shop_name="Attribution Shop",
        worker_role="worker",
        worker_email="eve@attr.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={"can_sell": True},
    )
    await eve.insert()

    item = Inventory(
        product_name="Attribution Test Item",
        product_price=10.0,
        amount_available=10,
        worker_shop_name="Attribution Shop",
        created_by="test_admin",
        sku="SKU-ATTR-1",
    )
    await item.insert()

    payload = TransactionCreate(
        customer_name="Customer",
        items=[
            TransactionItemCreate(
                product_id=str(item.id),
                product_name="Attribution Test Item",
                unit_price=10.0,
                quantity=1,
                subtotal=10.0,
            )
        ],
        total_price=10.0,
        # Eve tries to spoof Alice
        processed_by="Alice Honest",
        processed_by_id=str(alice.id),
    )

    # Eve executes the sale with her authenticated user_id
    result = await save_an_nsesa_transaction(
        payload=payload,
        shop_name="Attribution Shop",
        user_id=str(eve.id),
    )

    from beanie import PydanticObjectId
    tx = await Transaction.get(PydanticObjectId(result["transaction_id"]))
    assert tx is not None
    # Audit trail MUST point to Eve, NOT Alice
    assert tx.processed_by == "Eve Sneaky"
    assert tx.processed_by_id == str(eve.id)


@pytest.mark.asyncio
async def test_subordinate_without_permission_sale_uses_server_time():
    """
    A regular cashier may complete a sale with a stale client timestamp, but
    the transaction must use server time instead of the unauthorized date.
    """
    cashier = Stakeholder(
        worker_name="Cashier Joe",
        worker_shop_name="Backdate Shop",
        worker_role="worker",
        worker_email="joe@backdate.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
        permissions={"can_sell": True},  # does NOT have can_backdate_transactions
    )
    await cashier.insert()

    item = Inventory(
        product_name="Backdate Test Item",
        product_price=20.0,
        amount_available=5,
        worker_shop_name="Backdate Shop",
        created_by="test_admin",
        sku="SKU-BACK-1",
    )
    await item.insert()

    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
    payload = TransactionCreate(
        customer_name="Customer",
        items=[
            TransactionItemCreate(
                product_id=str(item.id),
                product_name="Backdate Test Item",
                unit_price=20.0,
                quantity=1,
                subtotal=20.0,
            )
        ],
        total_price=20.0,
        processed_by="Cashier Joe",
        created_at=thirty_days_ago,
    )

    before_sale = datetime.now(timezone.utc)
    result = await save_an_nsesa_transaction(
        payload=payload,
        shop_name="Backdate Shop",
        user_id=str(cashier.id),
    )

    transaction = await Transaction.get(result["transaction_id"])
    assert transaction is not None
    tx_created_at = transaction.created_at.replace(tzinfo=timezone.utc) if transaction.created_at.tzinfo is None else transaction.created_at
    assert abs((tx_created_at - before_sale).total_seconds()) < 1
    updated_item = await Inventory.get(item.id)
    assert updated_item is not None
    assert updated_item.amount_available == 4


@pytest.mark.asyncio
async def test_admin_can_backdate_transaction():
    """
    Store admin has authority to backdate offline ledger records.
    The transaction must succeed with the provided historical timestamp.
    """
    admin = Stakeholder(
        worker_name="Store Owner",
        worker_shop_name="Backdate Shop 2",
        worker_role="admin",
        worker_email="owner@backdate2.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
    )
    await admin.insert()

    item = Inventory(
        product_name="Backdate Admin Item",
        product_price=50.0,
        amount_available=5,
        worker_shop_name="Backdate Shop 2",
        created_by="test_admin",
        sku="SKU-BACK-2",
    )
    await item.insert()

    ten_days_ago = datetime.now(timezone.utc) - timedelta(days=10)
    payload = TransactionCreate(
        customer_name="Customer",
        items=[
            TransactionItemCreate(
                product_id=str(item.id),
                product_name="Backdate Admin Item",
                unit_price=50.0,
                quantity=1,
                subtotal=50.0,
            )
        ],
        total_price=50.0,
        processed_by="Store Owner",
        created_at=ten_days_ago,
    )

    result = await save_an_nsesa_transaction(
        payload=payload,
        shop_name="Backdate Shop 2",
        user_id=str(admin.id),
    )

    from beanie import PydanticObjectId
    tx = await Transaction.get(PydanticObjectId(result["transaction_id"]))
    assert tx is not None
    # Admin is allowed to record the backdated date
    tx_created = tx.created_at.replace(tzinfo=timezone.utc) if tx.created_at.tzinfo is None else tx.created_at
    assert abs((tx_created - ten_days_ago).total_seconds()) < 5
