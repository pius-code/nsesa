import pytest
from model.Transaction import Transaction, TransactionItem
from repository.transaction import get_transaction_by_receipt_id


@pytest.mark.asyncio
async def test_public_receipt_strips_unit_cost_and_internal_data():
    """
    DATA-01 Reproduction Test:
    When a customer or competitor requests a public receipt via /receipt/{receipt_id},
    the returned receipt MUST NOT expose:
    - items.unit_cost (wholesale profit margins)
    - internal staff notes
    - processed_by_id (internal staff DB IDs)
    - client_id
    """
    tx = Transaction(
        customer_name="John Doe",
        customer_number="0240000000",
        at_shop="Wholesale Boutique",
        total_price=100.0,
        receipt_id="WHOLESALE-TEST-1234",
        processed_by="Cashier",
        processed_by_id="660000000000000000000001",
        client_id="660000000000000000000099",
        note="INTERNAL NOTE: VIP customer, purchased at 80% markup from supplier X",
        items=[
            TransactionItem(
                product_id="prod_1",
                product_name="Luxury Perfume",
                unit_price=100.0,
                unit_cost=30.0,  # Wholesale cost: MUST NOT BE EXPOSED
                quantity=1,
                subtotal=100.0,
            )
        ],
    )
    await tx.insert()

    receipt = await get_transaction_by_receipt_id("WHOLESALE-TEST-1234")

    # If it returns a schema or dict or document, inspect exposed fields
    data = receipt.model_dump() if hasattr(receipt, "model_dump") else (receipt if isinstance(receipt, dict) else receipt.__dict__)

    # 1. unit_cost must NOT be present in items
    for item in data.get("items", []):
        item_dict = item if isinstance(item, dict) else (item.model_dump() if hasattr(item, "model_dump") else item.__dict__)
        assert "unit_cost" not in item_dict, "VULNERABILITY: Wholesale unit_cost leaked in public receipt!"

    # 2. Sensitive internal metadata must NOT be present
    assert "note" not in data or data.get("note") is None, "VULNERABILITY: Internal note leaked in public receipt!"
    assert "processed_by_id" not in data or data.get("processed_by_id") is None, "VULNERABILITY: Internal staff ID leaked in public receipt!"
    assert "client_id" not in data or data.get("client_id") is None, "VULNERABILITY: Internal client ID leaked in public receipt!"
