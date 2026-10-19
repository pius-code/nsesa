from model.Inventory import Inventory
from model.Category import Category
from model.Branch import Branch
from model.StockMovement import StockMovement
from schema.inventory import (
    InventoryCreate,
    InventoryUpdate,
    InventoryRestockRequest,
    BulkImportRowResult,
    BulkImportResponse,
)
from beanie import PydanticObjectId
from model.Stakeholder import Stakeholder
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from datetime import datetime, timezone
import csv
import io


async def _resolve_category(category_id: str | None, shop_name: str) -> Category | None: # noqa
    if not category_id:
        return None
    category = await Category.get(PydanticObjectId(category_id))
    if not category or category.is_deleted or category.worker_shop_name != shop_name: # noqa
        raise HTTPException(status_code=404, detail="Category not found")
    return category


async def add_to_shop_inventory(payload: InventoryCreate, admin: str):
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not worker_admin:
        return {"message": "Unauthorized to add inventory items"}  # noqa
    worker_admin_shop_name = worker_admin.worker_shop_name

    if worker_admin.worker_role not in ["admin", "super_admin"]:
        branch_name = worker_admin.worker_branch_name or None
    else:
        branch_name = payload.branch_name.strip() if payload.branch_name else (worker_admin.worker_branch_name or None)

    category = await _resolve_category(payload.category_id, worker_admin_shop_name)

    new_inventory_item = Inventory(
        product_name=payload.product_name,
        product_price=payload.product_price,
        cost_price=payload.cost_price or 0.0,
        amount_available=payload.amount_available,
        sku=payload.sku or None,
        created_by=admin,
        worker_shop_name=worker_admin_shop_name,
        branch_name=branch_name,
        category_id=str(category.id) if category else None,
        category_name=category.name if category else None,
        supplier_name=payload.supplier_name or None,
        supplier_contact=payload.supplier_contact or None,
    )
    try:
        await new_inventory_item.insert()
        # Log initial stock movement for the product ledger
        movement = StockMovement(
            product_id=str(new_inventory_item.id),
            product_name=new_inventory_item.product_name,
            sku=new_inventory_item.sku,
            shop_name=worker_admin_shop_name,
            branch_name=new_inventory_item.branch_name or worker_admin.worker_branch_name or "Main Branch",
            movement_type="INITIAL",
            quantity_change=new_inventory_item.amount_available,
            previous_quantity=0,
            new_quantity=new_inventory_item.amount_available,
            unit_cost=new_inventory_item.cost_price or 0.0,
            unit_price=new_inventory_item.product_price,
            performed_by_id=str(worker_admin.id),
            performed_by_name=worker_admin.worker_name,
            reason="Initial stock upon product creation",
            created_at=datetime.now(timezone.utc),
        )
        await movement.insert()
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Another product in this shop already uses that SKU") # noqa
    return {
        "message": "Inventory item added successfully",
        "inventory_id": str(new_inventory_item.id),
    }


async def get_all_inventory_items_for_shop(worker_id: str, branch_name: str | None = None):
    worker = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(worker_id))  # noqa
    if not worker:
        return {"message": "Unauthorized to view inventory items"}  # noqa
    filters = [Inventory.worker_shop_name == worker.worker_shop_name, Inventory.is_deleted == False] # noqa

    perms = worker.permissions or {}
    is_global = perms.get("is_global", False) or worker.worker_role in ("admin", "super_admin")

    main_branch = await Branch.find_one(
        Branch.shop_name == worker.worker_shop_name,
        Branch.is_main == True,
        Branch.is_active == True,
    )

    target_branch = branch_name if is_global else worker.worker_branch_name

    if target_branch and target_branch.strip().lower() != "all":
        is_main = main_branch and main_branch.branch_name.strip().lower() == target_branch.strip().lower()
        if is_main:
            filters.append(
                {
                    "$or": [
                        {"branch_name": target_branch},
                        {"branch_name": None},
                        {"branch_name": ""},
                        {"branch_name": {"$regex": r"^main(\s+branch)?$", "$options": "i"}},
                    ]
                }
            )
        else:
            filters.append(Inventory.branch_name == target_branch)

    items = await Inventory.find(*filters).sort(-Inventory.updated_at).to_list()
    return items



async def update_inventory_item(inventory_id: str, payload: InventoryUpdate, admin: str): # noqa
    admin_record = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not admin_record:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.worker_shop_name != admin_record.worker_shop_name:
        raise HTTPException(status_code=403, detail="Item does not belong to your shop")  # noqa

    if admin_record.worker_role not in ["admin", "super_admin"]:
        if item.branch_name and admin_record.worker_branch_name and item.branch_name != admin_record.worker_branch_name:
            raise HTTPException(status_code=403, detail="Cannot edit stock for another branch")

    update_data = payload.model_dump(exclude_none=True)

    if "category_id" in update_data:
        category = await _resolve_category(update_data.pop("category_id"), admin_record.worker_shop_name) # noqa
        item.category_id = str(category.id) if category else None
        item.category_name = category.name if category else None

    if "amount_available" in update_data:
        item.amount_available = update_data.pop("amount_available")
        item.is_available = item.amount_available > 0

    for field, value in update_data.items():
        setattr(item, field, value)

    try:
        await item.save()
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Another product in this shop already uses that SKU") # noqa
    return {"message": "Inventory item updated successfully", "item": item}


async def delete_inventory_item(inventory_id: str, admin: str):
    admin_record = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not admin_record:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.worker_shop_name != admin_record.worker_shop_name:
        raise HTTPException(status_code=403, detail="Item does not belong to your shop")  # noqa

    item.is_deleted = True
    await item.save()
    return {"message": "Inventory item deleted successfully"}


REQUIRED_BULK_COLUMNS = {"product_name", "product_price", "amount_available"}


async def bulk_import_inventory(file_bytes: bytes, admin: str) -> BulkImportResponse:
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not worker_admin:
        raise HTTPException(status_code=403, detail="Unauthorized")

    try:
        text = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded CSV") # noqa

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or not REQUIRED_BULK_COLUMNS.issubset({f.strip() for f in reader.fieldnames}): # noqa
        raise HTTPException(
            status_code=400,
            detail=f"CSV must include columns: {', '.join(sorted(REQUIRED_BULK_COLUMNS))} (optional: sku, category)", # noqa
        )

    categories = await Category.find(
        Category.worker_shop_name == worker_admin.worker_shop_name,
        Category.is_deleted == False, # noqa
    ).to_list()
    category_by_name = {c.name.strip().lower(): c for c in categories}

    results: list[BulkImportRowResult] = []
    created = 0

    for row_number, row in enumerate(reader, start=2):  # header is row 1
        product_name = (row.get("product_name") or "").strip()
        price_raw = (row.get("product_price") or "").strip()
        amount_raw = (row.get("amount_available") or "").strip()
        sku = (row.get("sku") or "").strip() or None
        category_name = (row.get("category") or "").strip()

        if not product_name:
            results.append(BulkImportRowResult(row=row_number, status="skipped", reason="Missing product_name")) # noqa
            continue

        try:
            price = float(price_raw)
            amount = int(amount_raw)
        except ValueError:
            results.append(BulkImportRowResult(
                row=row_number, status="skipped", product_name=product_name,
                reason="product_price/amount_available must be numeric",
            ))
            continue

        if price < 0 or amount < 0:
            results.append(BulkImportRowResult(
                row=row_number, status="skipped", product_name=product_name,
                reason="product_price/amount_available cannot be negative",
            ))
            continue

        category = category_by_name.get(category_name.lower()) if category_name else None

        item = Inventory(
            product_name=product_name,
            product_price=price,
            amount_available=amount,
            sku=sku,
            created_by=admin,
            worker_shop_name=worker_admin.worker_shop_name,
            category_id=str(category.id) if category else None,
            category_name=category.name if category else None,
        )

        try:
            await item.insert()
            if item.amount_available > 0:
                movement = StockMovement(
                    product_id=str(item.id),
                    product_name=item.product_name,
                    sku=item.sku,
                    shop_name=worker_admin.worker_shop_name,
                    branch_name=item.branch_name or worker_admin.worker_branch_name or "Main Branch",
                    movement_type="INITIAL",
                    quantity_change=item.amount_available,
                    previous_quantity=0,
                    new_quantity=item.amount_available,
                    unit_cost=item.cost_price or 0.0,
                    unit_price=item.product_price,
                    performed_by_id=str(worker_admin.id),
                    performed_by_name=worker_admin.worker_name,
                    reason="Initial stock via bulk import",
                    created_at=datetime.now(timezone.utc),
                )
                await movement.insert()
        except DuplicateKeyError:
            results.append(BulkImportRowResult(
                row=row_number, status="skipped", product_name=product_name,
                reason=f"SKU '{sku}' already exists in this shop",
            ))
            continue

        reason = None
        if category_name and not category:
            reason = f"Category '{category_name}' not found — added without a category" # noqa
        results.append(BulkImportRowResult(row=row_number, status="created", product_name=product_name, reason=reason)) # noqa
        created += 1

    return BulkImportResponse(
        total_rows=len(results),
        created=created,
        skipped=len(results) - created,
        results=results,
    )


async def restock_inventory_item(inventory_id: str, payload: InventoryRestockRequest, admin: str):
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))
    if not worker_admin:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item or item.is_deleted:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.worker_shop_name != worker_admin.worker_shop_name:
        raise HTTPException(status_code=403, detail="Item does not belong to your shop")

    prev_qty = item.amount_available
    new_qty = prev_qty + payload.added_quantity
    item.amount_available = new_qty
    item.is_available = new_qty > 0
    await item.save()

    reason = payload.reason.strip() if payload.reason and payload.reason.strip() else "No reason given"
    ts = payload.restock_date or datetime.now(timezone.utc)

    movement = StockMovement(
        product_id=str(item.id),
        product_name=item.product_name,
        sku=item.sku,
        shop_name=worker_admin.worker_shop_name,
        branch_name=item.branch_name or worker_admin.worker_branch_name or "Main Branch",
        movement_type="RESTOCK",
        quantity_change=payload.added_quantity,
        previous_quantity=prev_qty,
        new_quantity=new_qty,
        unit_cost=item.cost_price or 0.0,
        unit_price=item.product_price,
        performed_by_id=str(worker_admin.id),
        performed_by_name=worker_admin.worker_name,
        reason=reason,
        created_at=ts,
    )
    await movement.insert()

    return {
        "message": f"Successfully added {payload.added_quantity} units to stock.",
        "previous_quantity": prev_qty,
        "added_quantity": payload.added_quantity,
        "new_quantity": new_qty,
        "item": item,
    }


async def get_product_stock_logs(inventory_id: str, admin: str):
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))
    if not worker_admin:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item or item.is_deleted or item.worker_shop_name != worker_admin.worker_shop_name:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    logs = await StockMovement.find(
        StockMovement.product_id == str(item.id),
        StockMovement.shop_name == worker_admin.worker_shop_name,
    ).sort(-StockMovement.created_at).to_list()

    # Fallback for legacy items: if no movement log exists yet, display initial stock entry
    if not logs:
        synthetic = StockMovement(
            product_id=str(item.id),
            product_name=item.product_name,
            sku=item.sku,
            shop_name=item.worker_shop_name,
            branch_name=item.branch_name or "Main Branch",
            movement_type="INITIAL",
            quantity_change=item.amount_available,
            previous_quantity=0,
            new_quantity=item.amount_available,
            unit_cost=item.cost_price or 0.0,
            unit_price=item.product_price,
            performed_by_id=item.created_by or "",
            performed_by_name="Store System",
            reason="Initial stock recorded",
            created_at=item.created_at or datetime.now(timezone.utc),
        )
        return [synthetic]

    return logs
