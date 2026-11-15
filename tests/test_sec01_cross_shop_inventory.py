import pytest
from fastapi import HTTPException
from beanie import PydanticObjectId
from model.Inventory import Inventory
from schema.transaction import TransactionCreate, TransactionItemCreate
from repository.transaction import save_an_nsesa_transaction

@pytest.mark.asyncio
async def test_cannot_checkout_item_from_another_shop():
    """
    SEC-01 Test:
    Shop B worker attempts to buy Shop A's product using Shop A's product ID.
    The system MUST reject this with 404 (item not found in Shop B's inventory)
    and MUST NOT decrement Shop A's stock.
    """
    # 1. Setup Shop A's product
    shop_a_item = Inventory(
        product_name="MacBook Pro",
        product_price=2500.0,
        amount_available=10,
        worker_shop_name="Shop Alpha",
        created_by="admin_alpha",
    )
    await shop_a_item.insert()

    # 2. Worker from Shop Beta attempts to checkout Shop Alpha's item
    payload = TransactionCreate(
        customer_name="Attacker",
        items=[
            TransactionItemCreate(
                product_id=str(shop_a_item.id),
                product_name="MacBook Pro",
                unit_price=2500.0,
                quantity=2,
                subtotal=5000.0,
            )
        ],
        total_price=5000.0,
        processed_by="Beta Cashier",
    )

    # 3. Execution: This should raise HTTPException 404 because MacBook Pro does not belong to Shop Beta
    with pytest.raises(HTTPException) as exc_info:
        await save_an_nsesa_transaction(payload, shop_name="Shop Beta")

    assert exc_info.value.status_code == 404
    assert "not found" in exc_info.value.detail.lower()

    # Verify Shop Alpha's stock was NOT touched
    reloaded_item = await Inventory.get(shop_a_item.id)
    assert reloaded_item.amount_available == 10


@pytest.mark.asyncio
async def test_cannot_checkout_deleted_item():
    """
    Soft-deleted items in the same shop must also be rejected with 404.
    """
    deleted_item = Inventory(
        product_name="Old iPhone",
        product_price=800.0,
        amount_available=5,
        worker_shop_name="Shop Alpha",
        created_by="admin_alpha",
        is_deleted=True,
    )
    await deleted_item.insert()

    payload = TransactionCreate(
        customer_name="Buyer",
        items=[
            TransactionItemCreate(
                product_id=str(deleted_item.id),
                product_name="Old iPhone",
                unit_price=800.0,
                quantity=1,
                subtotal=800.0,
            )
        ],
        total_price=800.0,
        processed_by="Alpha Cashier",
    )

    with pytest.raises(HTTPException) as exc_info:
        await save_an_nsesa_transaction(payload, shop_name="Shop Alpha")

    assert exc_info.value.status_code == 404
