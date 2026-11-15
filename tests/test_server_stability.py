import pytest
from starlette.requests import Request
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from model.Inventory import Inventory
from model.Transaction import Transaction, TransactionItem
from model.Stakeholder import Stakeholder
from schema.transaction import AddItemsRequest, TransactionItemCreate
from repository.transaction import add_items_to_pending_order
from core.limiter import get_real_client_ip


@pytest.mark.asyncio
async def test_add_items_to_pending_order_does_not_crash():
    """
    Verifies that inventory_items_map is initialized and adding items
    to a pending order works atomically without throwing NameError.
    """
    admin = Stakeholder(
        worker_name="Store Admin",
        worker_shop_name="Pending Order Shop",
        worker_role="admin",
        worker_email="admin@poshop.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
    )
    await admin.insert()

    item = Inventory(
        product_name="Orange Juice",
        product_price=25.0,
        amount_available=20,
        sku="SKU-OJ-1",
        worker_shop_name="Pending Order Shop",
        created_by="admin@poshop.com",
    )
    await item.insert()

    tx = Transaction(
        receipt_id="PO-TEST-001",
        customer_name="John Doe",
        at_shop="Pending Order Shop",
        items=[
            TransactionItem(
                product_id=str(item.id),
                product_name="Orange Juice",
                unit_price=25.0,
                unit_cost=15.0,
                quantity=1,
                subtotal=25.0,
            )
        ],
        total_price=25.0,
        status="pending",
        processed_by="Store Admin",
    )
    await tx.insert()

    payload = AddItemsRequest(
        items=[
            TransactionItemCreate(
                product_id=str(item.id),
                product_name="Orange Juice",
                unit_price=25.0,
                quantity=2,
                subtotal=50.0,
            )
        ]
    )

    # Call add_items_to_pending_order
    res = await add_items_to_pending_order(
        transaction_id=str(tx.id),
        payload=payload,
        worker_id=str(admin.id),
    )

    assert res["message"] == "Items added successfully"
    updated_tx = await Transaction.get(tx.id)
    assert updated_tx.total_price == 75.0
    assert updated_tx.items[0].quantity == 3

    # Inventory amount should be decremented by 2 (20 - 2 = 18)
    updated_item = await Inventory.get(item.id)
    assert updated_item.amount_available == 18


def test_get_real_client_ip_handles_proxies():
    """
    Verifies that get_real_client_ip extracts client IP from X-Forwarded-For
    and CF-Connecting-IP correctly instead of using proxy IP.
    """
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "headers": [
            (b"x-forwarded-for", b"203.0.113.195, 70.41.3.18, 150.172.238.178"),
        ],
    }
    req = Request(scope)
    assert get_real_client_ip(req) == "203.0.113.195"

    cf_scope = {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "headers": [
            (b"cf-connecting-ip", b"198.51.100.42"),
            (b"x-forwarded-for", b"10.0.0.1"),
        ],
    }
    cf_req = Request(cf_scope)
    assert get_real_client_ip(cf_req) == "198.51.100.42"
