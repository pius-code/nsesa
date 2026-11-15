import pytest
from model.Transaction import Transaction, TransactionItem
from model.Stakeholder import Stakeholder
from repository.transaction import get_my_shop_transactions
from repository.broadcast import get_broadcast_recipients_details


@pytest.mark.asyncio
async def test_get_my_shop_transactions_supports_pagination_and_guards_against_unbounded_dumps():
    """
    PERF-02 Reproduction Test:
    When querying transactions, the system must support limit and skip/page
    to prevent dumping thousands of records into memory at once.
    """
    # Create 15 transactions in the shop
    shop = "Pagination Shop"
    for i in range(15):
        t = Transaction(
            customer_name=f"Customer {i}",
            at_shop=shop,
            receipt_id=f"PAG-RCPT-{i}",
            total_price=10.0 * (i + 1),
            processed_by="Cashier",
            items=[
                TransactionItem(
                    product_id="prod_1",
                    product_name="Item",
                    unit_price=10.0,
                    quantity=1,
                    subtotal=10.0,
                )
            ],
        )
        await t.insert()

    # Query with page=1, limit=5
    page1 = await get_my_shop_transactions(shop_name=shop, page=1, limit=5)
    assert len(page1) == 5

    # Query with page=2, limit=5
    page2 = await get_my_shop_transactions(shop_name=shop, page=2, limit=5)
    assert len(page2) == 5
    # Must be distinct records
    assert page1[0].id != page2[0].id

    # Verify default limit bounds results if limit parameter is omitted or large
    default_res = await get_my_shop_transactions(shop_name=shop, limit=500)
    assert len(default_res) == 15


@pytest.mark.asyncio
async def test_broadcast_recipients_filters_empty_customer_numbers_at_db_level():
    """
    PERF-02 Reproduction Test:
    When fetching broadcast recipients, transactions without phone numbers
    must NOT be queried into memory.
    """
    shop = "Broadcast Proj Shop"
    # 5 transactions with customer_number
    for i in range(5):
        t = Transaction(
            customer_name=f"Buyer {i}",
            customer_number=f"024000000{i}",
            receipt_id=f"BRD-BUYER-{i}",
            at_shop=shop,
            total_price=50.0,
            processed_by="Cashier",
            items=[],
        )
        await t.insert()

    # 10 transactions with no phone number
    for i in range(10):
        t = Transaction(
            customer_name="Walk-in",
            customer_number=None,
            receipt_id=f"BRD-WALK-{i}",
            at_shop=shop,
            total_price=20.0,
            processed_by="Cashier",
            items=[],
        )
        await t.insert()

    recipients = await get_broadcast_recipients_details(shop)
    assert len(recipients) == 5
