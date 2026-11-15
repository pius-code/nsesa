import pytest
from fastapi import HTTPException
from model.Inventory import Inventory
from model.Transaction import Transaction
from schema.transaction import TransactionCreate, TransactionItemCreate
from repository.transaction import save_an_nsesa_transaction

@pytest.mark.asyncio
async def test_cannot_tamper_unit_price_or_total_price():
    """
    FIN-01 Reproduction Test:
    A product in inventory has a catalog price of GHS 500.00.
    A malicious actor or tampered client attempts to checkout with:
    - unit_price = 1.00
    - subtotal = 1.00
    - total_price = 1.00

    Expected behavior:
    - The backend rejects price tampering with HTTP 400 (Price mismatch),
      OR enforces authoritative catalog price calculation.
    - Transaction MUST NEVER record total_price = 1.00 for a GHS 500.00 item.

    Vulnerable behavior:
    - Backend blindly trusts payload.total_price and item.unit_price,
      selling a GHS 500.00 item for GHS 1.00.
    """
    item = Inventory(
        product_name="Designer Watch",
        product_price=500.0,
        amount_available=5,
        sku="SKU-WATCH-1",
        worker_shop_name="Luxury Store",
        created_by="admin_lux",
    )
    await item.insert()

    # Attacker tampers with price
    tampered_payload = TransactionCreate(
        customer_name="Tamperer",
        items=[
            TransactionItemCreate(
                product_id=str(item.id),
                product_name="Designer Watch",
                unit_price=1.00,        # Tampered (DB has 500.0)
                quantity=1,
                subtotal=1.00,          # Tampered
            )
        ],
        total_price=1.00,               # Tampered
        processed_by="Cashier",
    )

    # 1. Verification: The backend must reject the price discrepancy
    with pytest.raises(HTTPException) as exc_info:
        await save_an_nsesa_transaction(tampered_payload, shop_name="Luxury Store")

    assert exc_info.value.status_code == 400
    assert "price" in exc_info.value.detail.lower()

    # 2. Verify no discounted transaction was recorded
    saved_txs = await Transaction.find(Transaction.at_shop == "Luxury Store").to_list()
    assert len(saved_txs) == 0


@pytest.mark.asyncio
async def test_legitimate_checkout_records_authoritative_catalog_price():
    """
    When client sends correct matching price, transaction is saved
    with authoritative server-recalculated values.
    """
    item = Inventory(
        product_name="Leather Shoes",
        product_price=150.0,
        cost_price=90.0,
        amount_available=10,
        sku="SKU-SHOES-1",
        worker_shop_name="Luxury Store",
        created_by="admin_lux",
    )
    await item.insert()

    legit_payload = TransactionCreate(
        customer_name="Honest Buyer",
        items=[
            TransactionItemCreate(
                product_id=str(item.id),
                product_name="Leather Shoes",
                unit_price=150.0,
                quantity=2,
                subtotal=300.0,
            )
        ],
        total_price=300.0,
        processed_by="Cashier",
    )

    res = await save_an_nsesa_transaction(legit_payload, shop_name="Luxury Store")
    assert res["message"] == "Transaction saved successfully"

    tx = await Transaction.get(res["transaction_id"])
    assert tx.total_price == 300.0
    assert tx.items[0].unit_price == 150.0
    assert tx.items[0].subtotal == 300.0
    assert tx.items[0].unit_cost == 90.0
