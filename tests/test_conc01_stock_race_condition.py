import asyncio
import pytest
from fastapi import HTTPException
from model.Inventory import Inventory
from schema.transaction import TransactionCreate, TransactionItemCreate
from repository.transaction import save_an_nsesa_transaction

@pytest.mark.asyncio
async def test_concurrent_checkouts_prevent_overselling():
    """
    CONC-01 Verification Test:
    A product has only 3 units in stock.
    10 concurrent checkout requests attempt to buy 1 unit each simultaneously.

    With atomic conditional updates ($gte):
    - Exactly 3 requests succeed.
    - Exactly 7 requests fail with HTTP 400 (Not enough stock).
    - Final stock in database is EXACTLY 0 (no negative stock, no double-spending).
    """
    item = Inventory(
        product_name="PlayStation 5",
        product_price=500.0,
        amount_available=3,
        worker_shop_name="Sony Store",
        created_by="admin_sony",
    )
    await item.insert()

    async def attempt_checkout(buyer_id: int):
        payload = TransactionCreate(
            customer_name=f"Buyer {buyer_id}",
            items=[
                TransactionItemCreate(
                    product_id=str(item.id),
                    product_name="PlayStation 5",
                    unit_price=500.0,
                    quantity=1,
                    subtotal=500.0,
                )
            ],
            total_price=500.0,
            processed_by="Cashier",
        )
        try:
            res = await save_an_nsesa_transaction(payload, shop_name="Sony Store")
            return ("SUCCESS", res)
        except HTTPException as e:
            return ("FAILED", e.status_code, e.detail)

    # Launch 10 concurrent requests
    results = await asyncio.gather(*[attempt_checkout(i) for i in range(10)])

    successes = [r for r in results if r[0] == "SUCCESS"]
    failures = [r for r in results if r[0] == "FAILED"]

    assert len(successes) == 3, f"Expected 3 successes, but got {len(successes)}"
    assert len(failures) == 7, f"Expected 7 failures, but got {len(failures)}"

    reloaded = await Inventory.get(item.id)
    assert reloaded.amount_available == 0
    assert reloaded.is_available is False


@pytest.mark.asyncio
async def test_multi_item_atomic_rollback_on_partial_failure():
    """
    CONC-03 & CONC-01 Test:
    Cart has 2 items:
    - Item 1 has 5 units available (buying 2).
    - Item 2 has 0 units available (buying 1).

    If Item 2 fails due to insufficient stock, Item 1 MUST be rolled back,
    so no partial inventory deduction remains in the database.
    """
    item1 = Inventory(
        product_name="Console",
        product_price=400.0,
        amount_available=5,
        sku="SKU-GAME-1",
        worker_shop_name="Game Shop",
        created_by="admin_game",
    )
    await item1.insert()

    item2 = Inventory(
        product_name="Controller",
        product_price=60.0,
        amount_available=0,
        sku="SKU-GAME-2",
        worker_shop_name="Game Shop",
        created_by="admin_game",
    )
    await item2.insert()


    payload = TransactionCreate(
        customer_name="Gamer",
        items=[
            TransactionItemCreate(
                product_id=str(item1.id),
                product_name="Console",
                unit_price=400.0,
                quantity=2,
                subtotal=800.0,
            ),
            TransactionItemCreate(
                product_id=str(item2.id),
                product_name="Controller",
                unit_price=60.0,
                quantity=1,
                subtotal=60.0,
            ),
        ],
        total_price=860.0,
        processed_by="Cashier",
    )

    with pytest.raises(HTTPException) as exc_info:
        await save_an_nsesa_transaction(payload, shop_name="Game Shop")

    assert exc_info.value.status_code == 400
    assert "not enough stock" in exc_info.value.detail.lower()

    # Verify Item 1 was completely rolled back and still has 5 units
    reloaded_item1 = await Inventory.get(item1.id)
    assert reloaded_item1.amount_available == 5
    assert reloaded_item1.is_available is True
