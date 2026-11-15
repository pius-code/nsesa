# repository/transaction.py
from fastapi import HTTPException, BackgroundTasks
from beanie import PydanticObjectId
from model.Transaction import Transaction, TransactionItem
from schema.transaction import (
    TransactionCreate, TransactionActionRequest, TransactionEditRequest,
    ResendReceiptRequest, CompletePaymentRequest, AddItemsRequest,
    PublicReceiptResponse, PublicReceiptItem, CustomerReviewCreate, ShopReviewReply,
) # noqa
from model.Inventory import Inventory
from model.Stakeholder import Stakeholder
from model.Client import Client
from model.Branch import Branch
from beanie.operators import Or, In
from utils.arkesel_sms import send_transaction_receipt_sms, send_refund_notice_sms # noqa
from repository.transaction_audit import log_transaction_action, get_transaction_audit_log # noqa
from datetime import datetime, timedelta, timezone
from pymongo import ReturnDocument
import os
import re
import secrets

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")


def _slugify_shop_name(shop_name: str) -> str:
    # Shop names are free text (spaces, apostrophes, "&", etc.) but this
    # becomes a literal URL path segment for the receipt link — anything
    # that isn't alphanumeric collapses to a single hyphen so the link
    # never breaks, whether it's clicked in a browser or tapped from an SMS. # noqa
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", shop_name).strip("-")
    return slug.lower() or "shop"


async def save_an_nsesa_transaction(payload: TransactionCreate, shop_name: str, background_tasks: BackgroundTasks = None, user_id: str | None = None): # noqa
    # 1. Atomically validate and decrement inventory items directly in the database
    inventory_col = Inventory.get_pymongo_collection()
    decremented_items: list[tuple[PydanticObjectId, int]] = []
    inventory_items_map = {}

    for item in payload.items:
        try:
            item_obj_id = PydanticObjectId(item.product_id)
        except Exception:
            for p_id, p_qty in decremented_items:
                await inventory_col.update_one(
                    {"_id": p_id},
                    {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
                )
            raise HTTPException(status_code=400, detail=f"Invalid product ID format for {item.product_name}")

        # Atomic conditional update prevents TOCTOU race conditions and negative inventory
        updated_doc = await inventory_col.find_one_and_update(
            {
                "_id": item_obj_id,
                "worker_shop_name": shop_name,
                "is_deleted": False,
                "amount_available": {"$gte": item.quantity},
            },
            {
                "$inc": {"amount_available": -item.quantity},
            },
            return_document=ReturnDocument.AFTER,
        )

        if not updated_doc:
            # Roll back any items decremented earlier in this multi-item transaction
            for p_id, p_qty in decremented_items:
                await inventory_col.update_one(
                    {"_id": p_id},
                    {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
                )

            # Determine whether product is missing or out of stock
            existing = await Inventory.find_one(
                Inventory.id == item_obj_id,
                Inventory.worker_shop_name == shop_name,
                Inventory.is_deleted == False,
            )
            if not existing:
                raise HTTPException(
                    status_code=404,
                    detail=f"Product '{item.product_name}' not found in inventory.",
                )
            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"Not enough stock for '{item.product_name}'. Only {existing.amount_available} available.",
                )

        decremented_items.append((item_obj_id, item.quantity))

        # Flip availability flag if stock reaches 0
        if updated_doc.get("amount_available", 0) <= 0:
            await inventory_col.update_one(
                {"_id": item_obj_id},
                {"$set": {"is_available": False, "amount_available": 0}},
            )

        inventory_items_map[item.product_id] = Inventory.model_validate(updated_doc)

    # 4. Save the actual transaction document
    shop_image = None
    worker = None
    authenticated_worker = None

    if user_id:
        try:
            authenticated_worker = await Stakeholder.get(PydanticObjectId(user_id))
        except Exception:
            authenticated_worker = None

    if authenticated_worker:
        worker = authenticated_worker
        authoritative_processed_by = authenticated_worker.worker_name
        authoritative_processed_by_id = str(authenticated_worker.id)
    else:
        # Fallback for internal direct calls where user_id was omitted
        authoritative_processed_by = payload.processed_by or "worker"
        authoritative_processed_by_id = payload.processed_by_id or None
        if authoritative_processed_by_id:
            try:
                worker = await Stakeholder.get(PydanticObjectId(authoritative_processed_by_id))
            except Exception:
                worker = None

    try:
        admin = await Stakeholder.find_one(
            Stakeholder.worker_shop_name == shop_name,
            In(Stakeholder.worker_role, ["admin", "super_admin"]),
        )
        if admin and admin.worker_shop_image:
            shop_image = admin.worker_shop_image
        elif worker and worker.worker_shop_image:
            shop_image = worker.worker_shop_image
    except Exception:
        shop_image = None

    # Resolve a registered client, if one was picked, and snapshot their
    # details onto the transaction (customer_name/number/email stay as
    # explicit overrides if the caller already sent them)
    customer_name = payload.customer_name
    customer_number = payload.customer_number
    customer_email = payload.customer_email
    if payload.client_id:
        client = await Client.get(PydanticObjectId(payload.client_id))
        if not client or client.is_deleted or client.worker_shop_name != shop_name: # noqa
            raise HTTPException(status_code=404, detail="Client not found")
        customer_name = customer_name or client.client_name
        customer_number = customer_number or client.client_phone
        customer_email = customer_email or client.client_email

    new_id = PydanticObjectId()
    # Unguessable cryptographically random suffix prevents sequential enumeration
    receipt_rand = secrets.token_hex(4).upper()
    receipt_id = f"{_slugify_shop_name(shop_name)}-{receipt_rand}" # noqa
    ref_code = secrets.token_hex(8)
    tx_items = []
    calculated_total = 0.0

    for item in payload.items:
        inv_record = inventory_items_map.get(item.product_id)
        authoritative_price = round(inv_record.product_price, 2) if inv_record else round(item.unit_price, 2)
        cost = item.unit_cost if (item.unit_cost and item.unit_cost > 0) else (inv_record.cost_price if inv_record else 0.0)
        item_subtotal = round(authoritative_price * item.quantity, 2)
        calculated_total += item_subtotal

        tx_items.append(
            TransactionItem(
                product_id=item.product_id,
                product_name=inv_record.product_name if inv_record else item.product_name,
                unit_price=authoritative_price,
                unit_cost=cost,
                quantity=item.quantity,
                subtotal=item_subtotal,
            )
        )

    calculated_subtotal = round(calculated_total, 2)
    discount = max(0.0, round(payload.discount or 0.0, 2))
    tax = max(0.0, round(payload.tax or 0.0, 2))
    final_total = max(0.0, round(calculated_subtotal - discount + tax, 2))

    # Validate price integrity against client payload (allowing 0.05 tolerance for rounding)
    if abs(round(payload.total_price, 2) - final_total) > 0.05:
        for p_id, p_qty in decremented_items:
            await inventory_col.update_one(
                {"_id": p_id},
                {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
            )
        raise HTTPException(
            status_code=400,
            detail=f"Price mismatch: calculated total is GHS {final_total:.2f} (Subtotal: {calculated_subtotal:.2f}, Discount: {discount:.2f}, Tax: {tax:.2f}), but received GHS {payload.total_price:.2f}.",
        )

    now_utc = datetime.now(timezone.utc)
    if payload.created_at:
        target_dt = payload.created_at.replace(tzinfo=timezone.utc) if payload.created_at.tzinfo is None else payload.created_at
        diff_seconds = abs((target_dt - now_utc).total_seconds())
        # If backdating or forward-dating by more than 10 minutes, require elevated permissions
        if diff_seconds > 600:
            perms = (authenticated_worker.permissions or {}) if authenticated_worker else {}
            can_backdate = (
                (authenticated_worker and authenticated_worker.worker_role in ("admin", "super_admin"))
                or perms.get("can_backdate_transactions", False)
            )
            if not can_backdate:
                raise HTTPException(
                    status_code=403,
                    detail="Permission denied: Backdating transactions requires administrator role or 'can_backdate_transactions' permission.",
                )
            tx_timestamp = target_dt
        else:
            tx_timestamp = target_dt
    else:
        tx_timestamp = now_utc

    new_transaction = Transaction(
        id=new_id,
        receipt_id=receipt_id,
        shop_image=shop_image,
        customer_name=customer_name,
        items=tx_items,
        subtotal=calculated_subtotal,
        discount=discount,
        tax=tax,
        total_price=final_total,
        customer_number=customer_number,
        customer_email=customer_email,
        client_id=payload.client_id,
        payment_mode=None if payload.pay_later else payload.payment_mode,
        status="pending" if payload.pay_later else "success",
        note=payload.note,
        processed_by=authoritative_processed_by,
        processed_by_id=authoritative_processed_by_id,
        at_shop=shop_name,
        created_at=tx_timestamp,
        updated_at=tx_timestamp,
        branch_name=(
            payload.branch_name
            or (worker.worker_branch_name if worker else None)
            or next((inv.branch_name for inv in inventory_items_map.values() if inv and inv.branch_name), None)
        ),
        ref_code=ref_code,
    )
    try:
        await new_transaction.insert()  # noqa
    except Exception as e:
        for p_id, p_qty in decremented_items:
            await inventory_col.update_one(
                {"_id": p_id},
                {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
            )
        raise e


    # Pending (pay-later) orders haven't been paid yet — no receipt SMS until # noqa
    # payment is actually completed.
    if not payload.pay_later and payload.send_sms and new_transaction.customer_number and background_tasks: # noqa
        receipt_url = f"{FRONTEND_URL}/receipts/{new_transaction.receipt_id}?ref={ref_code}"
        background_tasks.add_task(
            send_transaction_receipt_sms,
            phone_number=new_transaction.customer_number,
            customer_name=new_transaction.customer_name,
            transaction_id=str(new_transaction.id),
            shop_name=shop_name,
            total_price=new_transaction.total_price,
            items=[item.model_dump() for item in new_transaction.items],
            receipt_url=receipt_url,
            payment_mode=new_transaction.payment_mode,
        )

    return {
        "message": "Transaction saved successfully",
        "transaction_id": str(new_transaction.id),
    }


# Mongo's equality match {is_deleted: false} does NOT match documents where
# the field is absent entirely — and every transaction created before this
# field existed has no is_deleted key at all. {is_deleted: null} is the one
# Mongo query that matches both "explicitly null" and "field missing", so
# OR-ing it in treats old, field-less documents as not-deleted.
def _not_deleted():
    return Or(Transaction.is_deleted == False, Transaction.is_deleted == None) # noqa


async def get_my_shop_transactions(
    shop_name: str,
    start_date: str | None = None,
    end_date: str | None = None,
    processed_by: str | None = None,
    status: str | None = None,
    branch_name: str | None = None,
    page: int = 1,
    limit: int | None = 100,
):
    """Get transactions for my shop, optionally filtered by date range / worker / status / branch with pagination""" # noqa
    filters = [Transaction.at_shop == shop_name, _not_deleted()]

    if status:
        filters.append(Transaction.status == status)
    if processed_by:
        filters.append(Transaction.processed_by == processed_by)
    if branch_name and branch_name.strip().lower() != "all":
        main_branch = await Branch.find_one(
            Branch.shop_name == shop_name, Branch.is_main == True, Branch.is_active == True
        )
        main_branch_name = main_branch.branch_name if main_branch else "Main Branch"
        target = branch_name.strip()
        is_main = target.lower() in ("main", "main branch", main_branch_name.lower())
        if is_main:
            filters.append({
                "$or": [
                    {"branch_name": target},
                    {"branch_name": main_branch_name},
                    {"branch_name": None},
                    {"branch_name": ""},
                    {"branch_name": {"$regex": r"^main(\s+branch)?$", "$options": "i"}},
                ]
            })
        else:
            filters.append(Transaction.branch_name == target)
    if start_date:
        try:
            start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc) # noqa
        except ValueError:
            raise HTTPException(status_code=400, detail="start_date must be YYYY-MM-DD") # noqa
        filters.append(Transaction.created_at >= start_dt)
    if end_date:
        try:
            end_dt = datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1) # noqa
        except ValueError:
            raise HTTPException(status_code=400, detail="end_date must be YYYY-MM-DD") # noqa
        filters.append(Transaction.created_at < end_dt)

    query = Transaction.find(*filters).sort(-Transaction.created_at)
    if limit is not None and limit > 0:
        skip = max(0, (page - 1) * limit) if page > 0 else 0
        query = query.skip(skip).limit(limit)
    return await query.to_list()


async def get_processed_by_options(shop_name: str) -> list[str]:
    """Distinct worker names who've processed a sale for this shop — powers the Person filter""" # noqa
    collection = Transaction.get_pymongo_collection()
    names = await collection.distinct("processed_by", {"at_shop": shop_name})
    return sorted(n for n in names if n)


async def get_transactions_by_client(client_id: str, shop_name: str):
    """Purchase history for a registered client, scoped to their shop"""
    return await Transaction.find(
        Transaction.client_id == client_id,
        Transaction.at_shop == shop_name,
        _not_deleted(),
    ).sort(-Transaction.created_at).to_list() # noqa


async def get_transaction_by_receipt_id(receipt_id: str) -> PublicReceiptResponse:
    transaction = await Transaction.find_one(
        Transaction.receipt_id == receipt_id, _not_deleted()
    )
    if not transaction:
        raise HTTPException(status_code=404, detail="Receipt not found")

    DEFAULT_FALLBACK = "https://res.cloudinary.com/dho3j5aqn/image/upload/v1780329934/simple1_jdsqio.avif"
    shop_image = transaction.shop_image
    if not shop_image or shop_image == DEFAULT_FALLBACK: # noqa
        admin = await Stakeholder.find_one(
            Stakeholder.worker_shop_name == transaction.at_shop,
            In(Stakeholder.worker_role, ["admin", "super_admin"]),
        )
        if admin and admin.worker_shop_image:
            shop_image = admin.worker_shop_image

    sanitized_items = [
        PublicReceiptItem(
            product_id=it.product_id,
            product_name=it.product_name,
            unit_price=it.unit_price,
            quantity=it.quantity,
            subtotal=it.subtotal,
        )
        for it in transaction.items
    ]

    return PublicReceiptResponse(
        receipt_id=transaction.receipt_id,
        at_shop=transaction.at_shop,
        shop_image=shop_image,
        customer_name=transaction.customer_name,
        items=sanitized_items,
        subtotal=getattr(transaction, "subtotal", transaction.total_price),
        discount=getattr(transaction, "discount", 0.0),
        tax=getattr(transaction, "tax", 0.0),
        total_price=transaction.total_price,
        payment_mode=transaction.payment_mode,
        status=transaction.status,
        created_at=transaction.created_at,
        branch_name=transaction.branch_name,
        rating=transaction.rating,
        review_comment=transaction.review_comment,
        reviewed_at=transaction.reviewed_at,
        shop_reply=transaction.shop_reply,
        shop_replied_at=transaction.shop_replied_at,
    )


async def _get_admin_and_shop(admin_id: str) -> Stakeholder:
    admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin_id)) # noqa
    if not admin:
        raise HTTPException(status_code=403, detail="Unauthorized")
    return admin


async def _get_transaction_in_shop(transaction_id: str, shop_name: str) -> Transaction: # noqa
    transaction = await Transaction.get(PydanticObjectId(transaction_id))
    if not transaction or transaction.is_deleted or transaction.at_shop != shop_name: # noqa
        raise HTTPException(status_code=404, detail="Transaction not found")
    return transaction


async def _restock_items(items: list[TransactionItem]):
    for item in items:
        try:
            inv = await Inventory.get(PydanticObjectId(item.product_id))
        except Exception:
            continue
        if not inv:
            continue
        await inv.inc({Inventory.amount_available: item.quantity})  # noqa
        if not inv.is_available:
            await inv.set({Inventory.is_available: True})  # noqa


async def delete_transaction(transaction_id: str, payload: TransactionActionRequest, admin_id: str): # noqa
    admin = await _get_admin_and_shop(admin_id)
    transaction = await _get_transaction_in_shop(transaction_id, admin.worker_shop_name) # noqa

    await _restock_items(transaction.items)
    transaction.is_deleted = True
    await transaction.save()

    await log_transaction_action(
        transaction_id=str(transaction.id),
        action="deleted",
        performed_by=admin_id,
        performed_by_name=admin.worker_name,
        reason=payload.reason,
        at_shop=admin.worker_shop_name,
    )
    return {"message": "Transaction deleted successfully"}


async def refund_transaction(
    transaction_id: str,
    payload: TransactionActionRequest,
    admin_id: str,
    background_tasks: BackgroundTasks | None = None,
):
    admin = await _get_admin_and_shop(admin_id)
    transaction = await _get_transaction_in_shop(transaction_id, admin.worker_shop_name) # noqa

    if transaction.status == "returned":
        raise HTTPException(status_code=400, detail="Transaction has already been refunded") # noqa

    await _restock_items(transaction.items)
    transaction.status = "returned"
    await transaction.save()

    await log_transaction_action(
        transaction_id=str(transaction.id),
        action="refunded",
        performed_by=admin_id,
        performed_by_name=admin.worker_name,
        reason=payload.reason,
        at_shop=admin.worker_shop_name,
    )

    # Proactively confirm the refund by SMS when we have a number on file —
    # customers who hear nothing are far more likely to dispute the charge.
    if transaction.customer_number and background_tasks and transaction.receipt_id: # noqa
        receipt_url = f"{FRONTEND_URL}/receipts/{transaction.receipt_id}"
        background_tasks.add_task(
            send_refund_notice_sms,
            phone_number=transaction.customer_number,
            customer_name=transaction.customer_name,
            transaction_id=str(transaction.id),
            shop_name=admin.worker_shop_name,
            total_price=transaction.total_price,
            receipt_url=receipt_url,
        )

    return {"message": "Transaction refunded successfully", "transaction": transaction} # noqa


async def edit_transaction(transaction_id: str, payload: TransactionEditRequest, admin_id: str): # noqa
    admin = await _get_admin_and_shop(admin_id)
    transaction = await _get_transaction_in_shop(transaction_id, admin.worker_shop_name) # noqa

    if transaction.status != "success":
        raise HTTPException(status_code=400, detail="Only active (non-refunded) transactions can be edited") # noqa

    changes: dict = {}

    for field in ("customer_name", "customer_number", "customer_email", "payment_mode", "note"): # noqa
        new_value = getattr(payload, field)
        if new_value is not None and new_value != getattr(transaction, field):
            changes[field] = {"old": getattr(transaction, field), "new": new_value} # noqa
            setattr(transaction, field, new_value)

    if payload.items is not None:
        old_quantities = {i.product_id: i.quantity for i in transaction.items}
        new_quantities = {i.product_id: i.quantity for i in payload.items}
        product_ids = set(old_quantities) | set(new_quantities)
        deltas = {
            pid: new_quantities.get(pid, 0) - old_quantities.get(pid, 0)
            for pid in product_ids
            if new_quantities.get(pid, 0) != old_quantities.get(pid, 0)
        }

        inventory_cache: dict[str, Inventory] = {}
        for product_id, delta in deltas.items():
            inv = await Inventory.find_one(
                Inventory.id == PydanticObjectId(product_id),
                Inventory.worker_shop_name == admin.worker_shop_name,
                Inventory.is_deleted == False,
            )
            if not inv:
                raise HTTPException(status_code=404, detail=f"Product {product_id} not found") # noqa
            if delta > 0 and inv.amount_available < delta:
                raise HTTPException(
                    status_code=400,
                    detail=f"Not enough stock for '{inv.product_name}' to increase quantity", # noqa
                )
            inventory_cache[product_id] = inv

        for product_id, delta in deltas.items():
            inv = inventory_cache[product_id]
            await inv.inc({Inventory.amount_available: -delta})  # noqa
            new_amount = inv.amount_available - delta
            if new_amount <= 0:
                await inv.set({Inventory.is_available: False, Inventory.amount_available: 0}) # noqa
            elif not inv.is_available:
                await inv.set({Inventory.is_available: True})  # noqa

        updated_items = []
        for i in payload.items:
            inv = inventory_cache.get(i.product_id)
            if not inv:
                inv = await Inventory.find_one(
                    Inventory.id == PydanticObjectId(i.product_id),
                    Inventory.worker_shop_name == admin.worker_shop_name,
                    Inventory.is_deleted == False,
                )
            auth_price = round(inv.product_price, 2) if inv else round(i.unit_price, 2)
            subtotal = round(auth_price * i.quantity, 2)
            updated_items.append(
                TransactionItem(
                    product_id=i.product_id,
                    product_name=inv.product_name if inv else i.product_name,
                    unit_price=auth_price,
                    unit_cost=inv.cost_price if inv else (i.unit_cost or 0.0),
                    quantity=i.quantity,
                    subtotal=subtotal,
                )
            )
        new_subtotal = round(sum(i.subtotal for i in updated_items), 2)
        discount = getattr(transaction, "discount", 0.0) or 0.0
        tax = getattr(transaction, "tax", 0.0) or 0.0
        new_total = max(0.0, round(new_subtotal - discount + tax, 2))
        changes["items"] = {
            "old": [i.model_dump() for i in transaction.items],
            "new": [i.model_dump() for i in updated_items],
        }
        changes["total_price"] = {"old": transaction.total_price, "new": new_total} # noqa
        transaction.items = updated_items
        transaction.subtotal = new_subtotal
        transaction.total_price = new_total

    if not changes:
        return {"message": "No changes to apply"}

    await transaction.save()
    await log_transaction_action(
        transaction_id=str(transaction.id),
        action="edited",
        performed_by=admin_id,
        performed_by_name=admin.worker_name,
        reason=payload.reason,
        at_shop=admin.worker_shop_name,
        changes=changes,
    )
    return {"message": "Transaction updated successfully", "transaction": transaction} # noqa


async def get_transaction_history(transaction_id: str, admin_id: str):
    admin = await _get_admin_and_shop(admin_id)
    await _get_transaction_in_shop(transaction_id, admin.worker_shop_name)
    return await get_transaction_audit_log(transaction_id, admin.worker_shop_name) # noqa


async def resend_receipt(
    transaction_id: str,
    payload: ResendReceiptRequest,
    worker_id: str,
    background_tasks: BackgroundTasks,
):
    worker = await _get_admin_and_shop(worker_id)
    transaction = await _get_transaction_in_shop(transaction_id, worker.worker_shop_name) # noqa

    if not transaction.receipt_id:
        raise HTTPException(status_code=400, detail="This transaction has no receipt to send") # noqa

    number_changed = transaction.customer_number != payload.customer_number
    if number_changed:
        transaction.customer_number = payload.customer_number
        await transaction.save()

    receipt_url = f"{FRONTEND_URL}/receipts/{transaction.receipt_id}"
    background_tasks.add_task(
        send_transaction_receipt_sms,
        phone_number=payload.customer_number,
        customer_name=transaction.customer_name,
        transaction_id=str(transaction.id),
        shop_name=worker.worker_shop_name,
        total_price=transaction.total_price,
        items=[item.model_dump() for item in transaction.items],
        receipt_url=receipt_url,
        payment_mode=transaction.payment_mode,
    )

    await log_transaction_action(
        transaction_id=str(transaction.id),
        action="receipt_resent",
        performed_by=worker_id,
        performed_by_name=worker.worker_name,
        reason=(
            f"Resent to {payload.customer_number}"
            + (" (number corrected)" if number_changed else "")
        ),
        at_shop=worker.worker_shop_name,
    )

    return {"message": "Receipt resent successfully"}


async def complete_pending_payment(
    transaction_id: str,
    payload: CompletePaymentRequest,
    worker_id: str,
    background_tasks: BackgroundTasks | None,
):
    worker = await _get_admin_and_shop(worker_id)
    transaction = await _get_transaction_in_shop(transaction_id, worker.worker_shop_name) # noqa

    if transaction.status != "pending":
        raise HTTPException(status_code=400, detail="This order is not pending payment") # noqa

    transaction.status = "success"
    transaction.payment_mode = payload.payment_mode
    await transaction.save()

    await log_transaction_action(
        transaction_id=str(transaction.id),
        action="payment_completed",
        performed_by=worker_id,
        performed_by_name=worker.worker_name,
        reason=f"Paid via {payload.payment_mode}",
        at_shop=worker.worker_shop_name,
    )

    if payload.send_sms and transaction.customer_number and transaction.receipt_id and background_tasks: # noqa
        receipt_url = f"{FRONTEND_URL}/receipts/{transaction.receipt_id}"
        background_tasks.add_task(
            send_transaction_receipt_sms,
            phone_number=transaction.customer_number,
            customer_name=transaction.customer_name,
            transaction_id=str(transaction.id),
            shop_name=worker.worker_shop_name,
            total_price=transaction.total_price,
            items=[item.model_dump() for item in transaction.items],
            receipt_url=receipt_url,
            payment_mode=transaction.payment_mode,
        )

    return {"message": "Payment recorded successfully", "transaction": transaction} # noqa


async def add_items_to_pending_order(transaction_id: str, payload: AddItemsRequest, worker_id: str): # noqa
    worker = await _get_admin_and_shop(worker_id)
    transaction = await _get_transaction_in_shop(transaction_id, worker.worker_shop_name) # noqa

    if transaction.status != "pending":
        raise HTTPException(status_code=400, detail="Can only add items to a pending order") # noqa

    inventory_col = Inventory.get_pymongo_collection()
    decremented_items: list[tuple[PydanticObjectId, int]] = []
    inventory_items_map: dict[str, dict] = {}

    try:
        for item in payload.items:
            try:
                item_obj_id = PydanticObjectId(item.product_id)
            except Exception:
                for p_id, p_qty in decremented_items:
                    await inventory_col.update_one(
                        {"_id": p_id},
                        {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
                    )
                raise HTTPException(status_code=400, detail=f"Invalid product ID format for {item.product_name}")

            updated_doc = await inventory_col.find_one_and_update(
                {
                    "_id": item_obj_id,
                    "worker_shop_name": worker.worker_shop_name,
                    "is_deleted": False,
                    "amount_available": {"$gte": item.quantity},
                },
                {
                    "$inc": {"amount_available": -item.quantity},
                },
                return_document=ReturnDocument.AFTER,
            )

            if not updated_doc:
                for p_id, p_qty in decremented_items:
                    await inventory_col.update_one(
                        {"_id": p_id},
                        {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
                    )
                existing = await Inventory.find_one(
                    Inventory.id == item_obj_id,
                    Inventory.worker_shop_name == worker.worker_shop_name,
                    Inventory.is_deleted == False,
                )
                if not existing:
                    raise HTTPException(status_code=404, detail=f"Product '{item.product_name}' not found")
                else:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Not enough stock for '{item.product_name}'. Only {existing.amount_available} available.",
                    )

            decremented_items.append((item_obj_id, item.quantity))
            if updated_doc.get("amount_available", 0) <= 0:
                await inventory_col.update_one(
                    {"_id": item_obj_id},
                    {"$set": {"is_available": False, "amount_available": 0}},
                )

            inventory_items_map[item.product_id] = updated_doc

        items_by_id = {i.product_id: i for i in transaction.items}
        for new_item in payload.items:
            doc = inventory_items_map.get(new_item.product_id, {})
            auth_price = round(doc.get("product_price", new_item.unit_price), 2)
            calculated_subtotal = round(auth_price * new_item.quantity, 2)
            existing = items_by_id.get(new_item.product_id)
            if existing:
                existing.quantity += new_item.quantity
                existing.subtotal = round(existing.subtotal + calculated_subtotal, 2)
            else:
                transaction.items.append(
                    TransactionItem(
                        product_id=new_item.product_id,
                        product_name=doc.get("product_name", new_item.product_name),
                        unit_price=auth_price,
                        unit_cost=doc.get("cost_price", 0.0),
                        quantity=new_item.quantity,
                        subtotal=calculated_subtotal,
                    )
                )
                items_by_id[new_item.product_id] = transaction.items[-1]

        total_items_subtotal = round(sum(i.subtotal for i in transaction.items), 2)
        transaction.subtotal = total_items_subtotal
        discount = getattr(transaction, "discount", 0.0) or 0.0
        tax = getattr(transaction, "tax", 0.0) or 0.0
        transaction.total_price = max(0.0, round(total_items_subtotal - discount + tax, 2))
        if payload.note is not None:
            transaction.note = payload.note
        await transaction.save()
        return {"message": "Items added successfully", "transaction": transaction}
    except HTTPException:
        raise
    except Exception as e:
        for p_id, p_qty in decremented_items:
            await inventory_col.update_one(
                {"_id": p_id},
                {"$inc": {"amount_available": p_qty}, "$set": {"is_available": True}},
            )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to add items to pending order: {str(e)}",
        )


async def cancel_pending_order(transaction_id: str, payload: TransactionActionRequest, worker_id: str): # noqa
    worker = await _get_admin_and_shop(worker_id)
    transaction = await _get_transaction_in_shop(transaction_id, worker.worker_shop_name) # noqa

    if transaction.status != "pending":
        raise HTTPException(
            status_code=400,
            detail="Only pending orders can be cancelled this way — use delete for completed transactions", # noqa
        )

    await _restock_items(transaction.items)
    transaction.is_deleted = True
    await transaction.save()

    await log_transaction_action(
        transaction_id=str(transaction.id),
        action="cancelled",
        performed_by=worker_id,
        performed_by_name=worker.worker_name,
        reason=payload.reason,
        at_shop=worker.worker_shop_name,
    )
    return {"message": "Order cancelled successfully"}


async def submit_customer_review(receipt_id: str, payload: CustomerReviewCreate) -> dict:
    transaction = await Transaction.find_one(
        Transaction.receipt_id == receipt_id, _not_deleted()
    )
    if not transaction:
        raise HTTPException(status_code=404, detail="Receipt not found")

    if transaction.reviewed_at is not None or not transaction.ref_code:
        raise HTTPException(status_code=400, detail="Feedback has already been submitted for this receipt.")

    if payload.ref != transaction.ref_code:
        raise HTTPException(status_code=403, detail="Invalid or expired feedback reference.")

    now_utc = datetime.now(timezone.utc)
    tx_time = (
        transaction.created_at.replace(tzinfo=timezone.utc)
        if transaction.created_at.tzinfo is None
        else transaction.created_at
    )
    hours_passed = (now_utc - tx_time).total_seconds() / 3600.0
    if hours_passed > 72.0:
        raise HTTPException(status_code=400, detail="The 72-hour feedback window for this purchase has expired.")

    transaction.rating = payload.rating
    transaction.review_comment = payload.comment.strip() if payload.comment else None
    transaction.reviewed_at = now_utc
    transaction.ref_code = None  # Single-use: immediately void token
    await transaction.save()

    return {
        "message": "Thank you! Your feedback has been recorded.",
        "rating": transaction.rating,
        "review_comment": transaction.review_comment,
    }


async def reply_to_customer_review(transaction_id: str, payload: ShopReviewReply, user_id: str) -> dict:
    worker = await _get_admin_and_shop(user_id)
    transaction = await _get_transaction_in_shop(transaction_id, worker.worker_shop_name)

    if not transaction.rating:
        raise HTTPException(status_code=400, detail="Cannot reply to a transaction that has no customer review.")

    now_utc = datetime.now(timezone.utc)
    transaction.shop_reply = payload.reply.strip()
    transaction.shop_replied_at = now_utc
    await transaction.save()

    return {
        "message": "Reply posted successfully",
        "shop_reply": transaction.shop_reply,
        "shop_replied_at": transaction.shop_replied_at,
    }
